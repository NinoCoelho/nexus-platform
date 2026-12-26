# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Minimal Microsoft Graph client (app-only) — shared by the SharePoint
connector and the OIDC directory job.

The `httpx.AsyncClient` is injected (tests pass a MockTransport); the token
stays only in the process memory and is NEVER logged. The app secret comes from the
org credential (write-only) resolved by the caller.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from urllib.parse import quote, unquote, urlparse

import httpx


TRANSIENT = frozenset({429, 502, 503, 504})
_ATTEMPTS = 3
_RETRY_BUDGET_S = 15.0  # total wait of one read: somebody may be looking at a spinner
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,80}$")
_SITE_REF = re.compile(r"^[A-Za-z0-9.-]+(:/[^?#\\]+)?$")


class GraphError(Exception):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


def failure_info(resp: httpx.Response) -> tuple[str, str]:
    """(Graph error code, request-id) of a failed response: the only parts of it that may be
    logged or shown. The message can quote user data, so it never leaves here."""
    try:
        body = resp.json()
        err = body.get("error") if isinstance(body, dict) else None
        code = str(err.get("code") or "") if isinstance(err, dict) else ""
    except ValueError:
        code = ""
    rid = resp.headers.get("request-id", "")
    return (code if _TOKEN_RE.match(code) else ""), (rid if _TOKEN_RE.match(rid) else "")


def valid_site_ref(site: str) -> bool:
    """``host`` or ``host:/sites/x``. The value goes into a Graph path: nothing that
    could change which resource is read."""
    decoded = unquote(site)
    return bool(_SITE_REF.match(site)) and not (
        "?" in decoded or "#" in decoded or "\\" in decoded
        or any(part in (".", "..") for part in decoded.split("/"))
    )


def is_personal_site(info: dict[str, Any]) -> bool:
    """A user's OneDrive site (or one without a usable address): never listed as a site."""
    url = urlparse(str(info.get("webUrl") or ""))
    return bool(not url.netloc or info.get("isPersonalSite") or url.path.strip("/").startswith("personal/")
                or "-my.sharepoint." in url.netloc)


def site_ref_from_link(text: str) -> str:
    """Site of a pasted SharePoint address (page, folder or sharing link) as ``host:/sites/x``;
    "" when the text is not one."""
    raw = text.strip()
    try:
        url = urlparse(raw if "://" in raw else f"https://{raw}")
        host = (url.hostname or "").lower()
    except ValueError:  # e.g. an unbalanced "["
        return ""
    if ".sharepoint." not in host or " " in host:
        return ""
    parts = [unquote(p) for p in url.path.split("/") if p]
    if parts and re.fullmatch(r":[a-z]:", parts[0]):  # sharing link: /:f:/s/Legal/..., /:f:/r/sites/Legal/...
        parts = parts[1:]
        if parts and parts[0] == "r":
            parts = parts[1:]
        elif parts:
            parts[0] = {"s": "sites", "t": "teams"}.get(parts[0], parts[0])
    if len(parts) < 2 or parts[0].lower() not in ("sites", "teams"):
        return host
    ref = f"{host}:/{parts[0]}/{quote(parts[1], safe='')}"
    return ref if valid_site_ref(ref) else ""


def _retry_wait(resp: httpx.Response, attempt: int) -> float:
    try:
        return max(0.0, float(resp.headers["retry-after"]))
    except (KeyError, ValueError):
        return float(2**attempt)


class GraphClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        tenant: str,
        client_id: str,
        client_secret: str,
        login_host: str,
        graph_base: str,
        token_provider: Callable[[], Awaitable[str]] | None = None,
    ) -> None:
        self._http = client
        self._tenant = tenant
        self._client_id = client_id
        self._secret = client_secret
        self._login_host = login_host.rstrip("/")
        self.base = graph_base.rstrip("/")
        self._token = ""
        self._expires = 0.0
        # Delegated (per-user) flows inject their own token source; the default stays
        # app-only client_credentials.
        self._provider = token_provider

    async def _ensure_token(self) -> str:
        if self._provider is not None:
            return await self._provider()
        if self._token and time.monotonic() < self._expires - 60:
            return self._token
        try:
            resp = await self._http.post(
                f"{self._login_host}/{self._tenant}/oauth2/v2.0/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._secret,
                    "scope": "https://graph.microsoft.com/.default",
                },
            )
        except httpx.HTTPError as exc:
            raise GraphError(f"token endpoint unreachable: {type(exc).__name__}") from exc
        if resp.status_code != 200:
            # the IdP body may echo details; only the status leaves here
            raise GraphError(f"app-only token rejected (HTTP {resp.status_code})", resp.status_code)
        data = resp.json()
        token = str(data.get("access_token") or "")
        if not token:
            raise GraphError("token response without access_token")
        self._token = token
        self._expires = time.monotonic() + int(data.get("expires_in") or 3600)
        return token

    async def request(
        self, method: str, url: str, *, json: Any = None,
        headers: dict[str, str] | None = None, retry_429: bool = False,
        content: bytes | None = None,
    ) -> httpx.Response:
        """`url` relative to the Graph base or absolute (nextLink/deltaLink).

        Throttling and transient failures (``TRANSIENT``) are retried for reads only: every GET,
        plus the POSTs that just query and say so with ``retry_429``. A write is never repeated.
        ``Retry-After`` is honoured within ``_RETRY_BUDGET_S``; a longer one ends the attempts.
        """
        token = await self._ensure_token()
        full = url if url.startswith("http") else f"{self.base}{url}"
        if not full.startswith(self.base):
            raise GraphError("URL outside the configured Graph")  # forged nextLink
        hdrs = {**(headers or {}), "Authorization": f"Bearer {token}"}
        attempts = _ATTEMPTS if retry_429 or method == "GET" else 1
        waited = 0.0
        for attempt in range(attempts):
            try:
                resp = await self._http.request(
                    method, full, json=json, content=content, headers=hdrs, follow_redirects=False,
                )
            except httpx.HTTPError as exc:
                raise GraphError(f"Graph unreachable: {type(exc).__name__}") from exc
            if resp.status_code not in TRANSIENT or attempt == attempts - 1:
                break
            wait = _retry_wait(resp, attempt)
            if waited + wait > _RETRY_BUDGET_S:
                break
            waited += wait
            await asyncio.sleep(wait)
        return resp

    async def download(self, url: str, max_bytes: int) -> bytes:
        """File content. Graph answers 302 to a pre-signed URL
        of another host: we follow BY HAND and WITHOUT the Authorization header (the app
        token must not leak to the CDN)."""
        resp = await self.request("GET", url)
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("location", "")
            if not loc.startswith("https://") and not loc.startswith(self.base):
                raise GraphError("invalid download redirect")
            try:
                resp = await self._http.get(loc, follow_redirects=False)
            except httpx.HTTPError as exc:
                raise GraphError(f"download unreachable: {type(exc).__name__}") from exc
        if resp.status_code != 200:
            raise GraphError(f"download HTTP {resp.status_code}", resp.status_code)
        if len(resp.content) > max_bytes:
            raise GraphError("file above the size limit")
        return resp.content

    async def upload_chunks(self, url: str, data: bytes, chunk: int) -> dict[str, Any]:
        """PUT `data` to a Graph upload-session URL in chunks. The session URL is pre-signed on
        another host: it is called WITHOUT the Authorization header (the token must not leak)."""
        if not url.startswith("https://"):
            raise GraphError("invalid upload session URL")
        total, resp = len(data), None
        for start in range(0, total, chunk):
            part = data[start:start + chunk]
            try:
                resp = await self._http.put(
                    url, content=part, follow_redirects=False,
                    headers={"Content-Range": f"bytes {start}-{start + len(part) - 1}/{total}"},
                )
            except httpx.HTTPError as exc:
                raise GraphError(f"upload unreachable: {type(exc).__name__}") from exc
            if resp.status_code not in (200, 201, 202):
                raise GraphError(f"upload HTTP {resp.status_code}", resp.status_code)
        out = resp.json() if resp is not None and resp.content else {}
        return out if isinstance(out, dict) else {}

    async def get_json(self, url: str) -> dict[str, Any]:
        resp = await self.request("GET", url)
        if resp.status_code != 200:
            raise GraphError(f"Graph HTTP {resp.status_code}", resp.status_code)
        data = resp.json()
        return data if isinstance(data, dict) else {}

    async def pages(self, url: str) -> AsyncIterator[dict[str, Any]]:
        """Iterates OData pages following @odata.nextLink."""
        nxt: str | None = url
        guard = 0
        while nxt and guard < 10000:
            guard += 1
            page = await self.get_json(nxt)
            yield page
            nxt = page.get("@odata.nextLink")
