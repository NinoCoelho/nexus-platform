# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Simple HTTP tool for the agent to reach external APIs."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from typing import Any

import httpcore
import httpx
from urllib.parse import urlsplit

from . import _tls_chain, tls_grants
from ..agent.llm import ToolSpec
from ..edition import by_edition

_STRIP_HTML_RE = re.compile(
    r"<script[^>]*>.*?</script>"
    r"|<style[^>]*>.*?</style>"
    r"|<!--.*?-->",
    re.DOTALL | re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_HTML_HINT_RE = re.compile(
    r"(?:<!DOCTYPE|<html|<head|<body|<div|<p\s|<span|</[a-z])",
    re.IGNORECASE,
)


def _strip_html(text: str) -> str:
    if not text or len(text) < 20:
        return text
    head = text[:500]
    if not _HTML_HINT_RE.search(head):
        return text
    cleaned = _STRIP_HTML_RE.sub(" ", text)
    cleaned = _TAG_RE.sub(" ", cleaned)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    return cleaned

_PRIVATE_HINT = (
    "the destination is a private/internal network address (loopback, LAN, link-local, "
    "cloud metadata, CGNAT or similar); http_call only reaches public internet hosts. "
    "Use the dedicated internal tools instead of http_call for local services."
)


def _ip_is_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv6Address) and ip.sixtofour is not None:
        if _ip_is_blocked(ip.sixtofour):
            return True
    return (
        ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast
        or ip.is_unspecified or ip.is_reserved
        or (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local)
        or (isinstance(ip, ipaddress.IPv4Address)
            and ip in ipaddress.ip_network("100.64.0.0/10"))  # CGNAT
    )


class PrivateAddressError(httpcore.ConnectError):
    """Raised before connecting to a non-public address (SSRF guard)."""


def _resolve_public(host: str, port: int) -> list[str]:
    """Resolve ``host`` and return its addresses, raising if ANY is non-public."""
    try:
        ip_lit = ipaddress.ip_address(host.strip("[]"))
        infos_ips = [str(ip_lit)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise httpcore.ConnectError(f"could not resolve host {host!r}: {exc}") from exc
        infos_ips = [i[4][0].split("%")[0] for i in infos]
    for a in infos_ips:
        if _ip_is_blocked(ipaddress.ip_address(a)):
            raise PrivateAddressError(f"request blocked: host {host!r} resolves to {a}; {_PRIVATE_HINT}")
    return infos_ips


class _GuardedBackend(httpcore.AsyncNetworkBackend):
    """Validates the resolved IP and connects to that IP (no DNS rebinding window).

    Runs for every new connection, so redirect hops are covered too. TLS SNI and
    certificate checks still use the original hostname (taken from the request).
    """

    def __init__(self) -> None:
        from httpcore._backends.auto import AutoBackend

        self._inner = AutoBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        ips = await asyncio.to_thread(_resolve_public, host, port)
        last: Exception | None = None
        for ip in dict.fromkeys(ips):  # every address was validated; try them like a normal connect
            try:
                return await self._inner.connect_tcp(
                    ip, port, timeout=timeout, local_address=local_address,
                    socket_options=socket_options)
            except httpcore.ConnectError as exc:
                last = exc
        raise last or httpcore.ConnectError("no address to connect to")

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise PrivateAddressError("unix sockets are not allowed")

    async def sleep(self, seconds):
        await self._inner.sleep(seconds)


def _guarded_client(*, verify: Any = True, **kw: Any) -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport(verify=verify)
    transport._pool._network_backend = _GuardedBackend()
    return httpx.AsyncClient(transport=transport, **kw)


def _check_url(url: str) -> HttpResult | None:
    """Fast, self-correcting pre-check of the initial URL (hops are guarded by the backend)."""
    host = urlsplit(url).hostname
    if not host:
        return None
    try:
        _resolve_public(host, urlsplit(url).port or 443)
    except PrivateAddressError as exc:
        return HttpResult(status=None, ok=False, body="", error=str(exc))
    except httpcore.ConnectError:
        return None  # unresolved: let the real request report it
    return None


_MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024
_DOWNLOAD_TIMEOUT = 300.0
_ERROR_BODY_BYTES = 8_192


def _err_text(exc: BaseException) -> str:
    """Error message never empty: httpx timeouts/disconnects come with str() == ''."""
    msg = str(exc).strip()
    if msg:
        return msg
    name = type(exc).__name__
    if isinstance(exc, httpx.TimeoutException):
        return f"{name}: the server did not respond in time (timeout)"
    if isinstance(exc, (httpx.TransportError, OSError)):
        return f"{name}: connection dropped or refused by the server"
    return name

HTTP_CALL_TOOL = ToolSpec(
    name="http_call",
    description=(
        "Make an HTTP GET or POST request to an external URL.\n\n"
        "Use ONLY for external APIs or web services. Do NOT use `http_call` to "
        "read local files or vault content — always use `vault_read`/`vault_list`/`vault_csv` "
        "for that. Do NOT use `http_call` to reach localhost services; the agent runs "
        "alongside the Nexus server and should use internal tools instead.\n\n"
        "For large files (CSV/ZIP/JSON datasets) pass `save_to` (a vault path, e.g. "
        "`data/comex.csv`): the response is streamed to the "
        + by_edition(
            "server's VAULT (the sandboxed `terminal` cannot see it) instead of returned, ",
            "vault instead of returned, ",
        )
        +         "and you get back the path and size. Then read it with `vault_csv` / "
        "`datatable_manage import_csv`. Never try DuckDB `httpfs` or network access "
        "from the analyze sandbox — it has no reliable network and a 30s limit. "
        "TLS is verified by default; hosts that omit their intermediate certificate "
        "(common on .gov.br) are handled automatically. If the site's certificate is "
        "EXPIRED or otherwise invalid and the data is public, retry with "
        "`insecure_tls: true` — the user is asked to confirm first, and the result "
        "reports `tls_verified: false`."
    ),
    parameters={
        "type": "object",
        "properties": {
            "method": {"type": "string", "enum": ["GET", "POST"], "description": "HTTP method."},
            "url": {"type": "string", "description": "Full URL to call."},
            "headers": {
                "type": "object",
                "additionalProperties": {"type": "string"},
                "description": (
                    "Optional request headers as a JSON object, e.g. "
                    '{"Authorization": "Bearer $TOKEN", "Accept": "application/json"}.'
                ),
            },
            "body": {"type": "object", "description": "Optional JSON body for POST."},
            "insecure_tls": {
                "type": "boolean",
                "description": (
                    "Skip TLS certificate verification (expired/invalid cert). Requires "
                    "the user's confirmation in chat. Only for public, non-sensitive data; "
                    "never send credentials with it."
                ),
            },
            "save_to": {
                "type": "string",
                "description": (
                    "Vault-relative path. When set, stream the response body to this "
                    "file (up to 200 MB, 300s) instead of returning it as text."
                ),
            },
        },
        "required": ["method", "url"],
    },
)


@dataclass
class HttpResult:
    status: int | None
    ok: bool
    body: str
    error: str | None = None
    tls_verified: bool = True

    def to_text(self) -> str:
        out: dict[str, Any] = {
            "status": self.status, "ok": self.ok, "body": self.body, "error": self.error,
        }
        if not self.tls_verified:
            out["tls_verified"] = False
        return json.dumps(out, ensure_ascii=False)


def _is_cert_error(exc: BaseException) -> bool:
    return "CERTIFICATE_VERIFY_FAILED" in str(exc) or "issuer certificate" in str(exc)


_APPROVE = {"yes", "y", "confirm", "approve", "allow", "ok", "true", "1"}
_CREDENTIAL_HEADERS = {"authorization", "cookie", "x-api-key", "proxy-authorization"}


async def _confirm_insecure(url: str, headers: dict, ask_user: Any | None) -> HttpResult | None:
    """`insecure_tls` gate: only with user confirmation and without credentials."""
    if any(str(k).lower() in _CREDENTIAL_HEADERS for k in headers):
        return HttpResult(status=None, ok=False, body="",
                          error="insecure_tls cannot be used with credentials in the headers")
    if ask_user is None:
        return HttpResult(status=None, ok=False, body="",
                          error="insecure_tls requires user confirmation, but there is no approval channel")
    host = urlsplit(url).hostname or url
    if tls_grants.is_granted(host):
        return None
    from ..i18n import current_language, t

    lang = current_language()
    once = t("http_call.insecure_once", lang)
    always = t("http_call.insecure_always", lang, host=host)
    no = t("http_call.insecure_no", lang)
    result = await ask_user.invoke({
        "kind": "choice",
        "choices": [once, always, no],
        "prompt": t("http_call.insecure_prompt", lang, host=host) + f"\n\n    {url}",
    })
    answer = str(getattr(result, "answer", "") or "").strip()
    if answer == always:
        tls_grants.grant(host)
        return None
    if answer == once or answer.lower() in _APPROVE:
        return None
    if getattr(result, "timed_out", False):
        return HttpResult(
            status=None, ok=False, body="",
            error=("request not executed: the confirmation to skip TLS verification got no answer "
                   "(the confirmation card appears in the chat and expires in 5 min). Tell the user "
                   "to answer 'Yes' on the card and try again."),
        )
    if getattr(result, "error", None):
        return HttpResult(status=None, ok=False, body="",
                          error=f"could not ask for confirmation: {result.error}")
    return HttpResult(status=None, ok=False, body="",
                      error="request not executed: the user declined to skip TLS verification")


def _normalize_headers(raw: Any) -> dict[str, str] | HttpResult:
    """Coerce the model's ``headers`` arg into a plain ``{name: value}`` dict.

    Models sometimes send a list of ``"Name: value"`` strings, a list of pairs or
    a JSON string instead of an object; httpx then dies with an opaque
    ``unpack`` ValueError. Accept those shapes, reject the rest with a clear error.
    """
    bad = HttpResult(
        status=None, ok=False, body="",
        error='`headers` must be a JSON object like {"Authorization": "Bearer $TOKEN"}',
    )
    if raw in (None, "", [], {}):
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = [raw]
    pairs: list[tuple[Any, Any]] = []
    if isinstance(raw, dict):
        pairs = list(raw.items())
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str) and ":" in item:
                k, _, v = item.partition(":")
                pairs.append((k, v))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                pairs.append((item[0], item[1]))
            else:
                return bad
    else:
        return bad
    out: dict[str, str] = {}
    for k, v in pairs:
        name = str(k).strip()
        if not name or v is None or isinstance(v, (dict, list)):
            return bad
        out[name] = str(v).strip()
    return out


class HttpCallHandler:
    def __init__(self) -> None:
        self._client = _guarded_client(timeout=30.0)

    async def invoke(self, args: dict[str, Any], ask_user: Any | None = None) -> HttpResult:
        # Tool-boundary substitution: ``$NAME`` placeholders in url, headers,
        # or body are resolved against env vars / secrets.toml right before
        # the request goes out. The LLM never sees the raw values.
        from ..secrets_substitute import resolve as _resolve_secrets
        from ..secrets_substitute import unresolved as _unresolved

        args = _resolve_secrets(args)
        # Only url/headers: that is where credentials live. In the body a "$ABC" may be plain text.
        missing = _unresolved([args.get("url", ""), args.get("headers") or {}])
        if missing:
            names = ", ".join(f"${n}" for n in missing)
            return HttpResult(
                status=None, ok=False, body="",
                error=(f"request not sent: credential placeholder(s) {names} could not be resolved "
                       "(no such credential available to this user). Check the name in Settings → Credentials."),
            )
        method = args.get("method", "GET").upper()
        url = args.get("url", "")
        headers = _normalize_headers(args.get("headers"))
        if isinstance(headers, HttpResult):
            return headers
        body = args.get("body")
        if not url:
            return HttpResult(status=None, ok=False, body="", error="`url` is required")
        blocked = await asyncio.to_thread(_check_url, url)
        if blocked is not None:
            return blocked
        save_to = args.get("save_to")
        insecure = args.get("insecure_tls") is True
        if insecure:
            refusal = await _confirm_insecure(url, headers, ask_user)
            if refusal is not None:
                return refusal
        if save_to:
            return await self._download(method, url, headers, body, str(save_to), insecure)
        if insecure:
            try:
                async with _guarded_client(timeout=30.0, verify=False) as c:  # noqa: S501 — confirmado
                    resp = await (c.post(url, json=body, headers=headers)
                                  if method == "POST" else c.get(url, headers=headers))
                return HttpResult(status=resp.status_code, ok=resp.is_success,
                                  body=_strip_html(resp.text)[:10_000], tls_verified=False)
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                return HttpResult(status=None, ok=False, body="", error=_err_text(exc), tls_verified=False)
        try:
            if method == "POST":
                resp = await self._client.post(url, json=body, headers=headers)
            else:
                resp = await self._client.get(url, headers=headers)
            return HttpResult(
                status=resp.status_code,
                ok=resp.is_success,
                body=_strip_html(resp.text)[:10_000],
            )
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            if _is_cert_error(exc):
                ctx = await asyncio.to_thread(_tls_chain.context_for, url)
                if ctx is not None:
                    try:
                        async with _guarded_client(timeout=30.0, verify=ctx) as c:
                            resp = await (c.post(url, json=body, headers=headers)
                                          if method == "POST" else c.get(url, headers=headers))
                        return HttpResult(
                            status=resp.status_code, ok=resp.is_success,
                            body=_strip_html(resp.text)[:10_000],
                        )
                    except (httpx.HTTPError, ValueError, TypeError) as exc2:
                        exc = exc2
            return HttpResult(status=None, ok=False, body="", error=_err_text(exc))

    async def _download(
        self, method: str, url: str, headers: dict, body: Any, save_to: str,
        insecure: bool = False,
    ) -> HttpResult:
        from .. import vault

        try:
            vault.assert_vault_writable(vault.normalize_rel(save_to))
            dest = vault.resolve_path(save_to)
        except (ValueError, PermissionError) as exc:
            return HttpResult(status=None, ok=False, body="", error=_err_text(exc))
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")

        async def _run(verify: Any) -> HttpResult:
            size = 0
            async with _guarded_client(timeout=_DOWNLOAD_TIMEOUT, verify=verify,
                                    follow_redirects=True) as c:
                async with c.stream(method, url, headers=headers,
                                    json=body if method == "POST" else None) as resp:
                    if not resp.is_success:
                        # The error body is the diagnosis (e.g. "No route found");
                        # without it the agent only sees "HTTP 500" and guesses.
                        raw = b""
                        async for chunk in resp.aiter_bytes():
                            raw += chunk
                            if len(raw) >= _ERROR_BODY_BYTES:
                                break
                        text = _strip_html(raw[:_ERROR_BODY_BYTES].decode("utf-8", "replace"))
                        return HttpResult(status=resp.status_code, ok=False, body=text[:2_000],
                                          error=f"HTTP {resp.status_code}")
                    with tmp.open("wb") as f:
                        async for chunk in resp.aiter_bytes():
                            size += len(chunk)
                            if size > _MAX_DOWNLOAD_BYTES:
                                raise ValueError(
                                    f"download exceeds {_MAX_DOWNLOAD_BYTES // 1024 // 1024} MB limit")
                            f.write(chunk)
            tmp.replace(dest)
            rel = vault.normalize_rel(save_to)
            return HttpResult(status=resp.status_code, ok=True,
                              body=json.dumps({"saved_to": rel, "bytes": size}))

        try:
            if insecure:
                res = await _run(False)
                res.tls_verified = False
                return res
            try:
                return await _run(True)
            except httpx.HTTPError as exc:
                if not _is_cert_error(exc):
                    raise
                ctx = await asyncio.to_thread(_tls_chain.context_for, url)
                if ctx is None:
                    raise
                return await _run(ctx)
        except (httpx.HTTPError, ValueError, TypeError, OSError) as exc:
            return HttpResult(status=None, ok=False, body="", error=_err_text(exc))
        finally:
            tmp.unlink(missing_ok=True)

    async def aclose(self) -> None:
        await self._client.aclose()
