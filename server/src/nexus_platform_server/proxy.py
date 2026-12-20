# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/api/{path} — the gateway's HTTP/SSE proxy to the user's worker (UDS).

The worker runs the full nexus app (HOME redirected); the gateway authenticates
the user (JWT/device), ensures the worker and relays the traffic — chat SSE,
sessions, vault, everything. No business rules from nexus here.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from typing import Any, AsyncIterator

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .auth import Principal

router = APIRouter()

_DROP_REQ = {
    "authorization", "host", "content-length", "connection", "cookie", "accept-encoding",
    # comes only from the authenticated account (below) — never from the client
    "x-nexus-lang",
    # external proxies (tailscale serve, cloudflared…): the worker rejects requests
    # with x-forwarded-*/forwarded (unconditional 401 — single-user
    # engine policy). The gateway is the only hop between browser and worker; an external
    # proxy header does not leak in.
    "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host",
    "x-forwarded-port", "x-forwarded-server", "forwarded",
    # cloudflared/edge: cf-* and cdn-loop come from the Cloudflare tunnel and
    # trigger the worker's "proxy headers -> 401" policy (cf-ray,
    # cf-connecting-ip). The gateway remains the only authenticated hop.
    "cf-ray", "cf-connecting-ip", "cf-ipcountry", "cf-visitor",
    "cf-warp-tag-id", "cf-worker", "cdn-loop", "true-client-ip", "x-real-ip",
}
_LANG_HEADER = "X-Nexus-Lang"
_ACCOUNT_LANGS = ("pt", "en", "es")
_DROP_RESP = {"content-length", "transfer-encoding", "connection", "content-encoding", "keep-alive"}

_MAX_BODY = 32 * 1024 * 1024  # 32 MiB


def _too_large() -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": "payload_too_large",
                "message": "request body exceeds the 32 MiB limit",
            }
        },
        status_code=413,
    )


log = logging.getLogger(__name__)

_STREAM_TIMEOUT = httpx.Timeout(connect=10.0, read=None, write=60.0, pool=60.0)


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="unauthorized")
    return principal


def _account_language(platform: Any, user_id: str) -> str | None:
    """Account language (``pt|en|es``) or None (follow the browser / read failure)."""
    try:
        user = platform.store.get_user(user_id)
    except Exception:  # noqa: BLE001 - language never takes the proxy down
        log.exception("proxy: failed to read the account language")
        return None
    lang = (user or {}).get("language")
    return lang if lang in _ACCOUNT_LANGS else None


_CLEAR_CONTEXT_RE = re.compile(r"^sessions/([^/]+)/clear-context/?$")
_DELETE_SESSION_RE = re.compile(r"^sessions/([^/]+)/?$")


def _reset_affinity_if_needed(
    platform: Any, user_id: str, method: str, path: str, status: int
) -> None:
    """Clearing the context (or deleting the session) restarts the conversation: the stored
    routing affinity comes from the history that just vanished. Without this, a
    "hi" after clearing would inherit the expensive model of an old complex request
    (the ratchet never downgrades within the session)."""
    if not 200 <= status < 300:
        return
    m = None
    if method == "POST":
        m = _CLEAR_CONTEXT_RE.match(path)
    elif method == "DELETE":
        m = _DELETE_SESSION_RE.match(path)
    if m is None:
        return
    with contextlib.suppress(Exception):
        platform.store.clear_session_routing(user_id, m.group(1))


_MCP_WRITE_RE = re.compile(r"^mcp/(config(/|$)|test/?$)")


def _path_is_ambiguous(path: str) -> bool:
    """True when ``path`` has dot or empty segments (``..``, ``.``, ``//``, ``\\``).

    httpx normalizes dot segments when it builds the upstream URL, so a guard that
    matches the raw path (``_MCP_WRITE_RE``) would see ``../mcp/config`` while the
    worker receives ``/mcp/config``. Refusing such paths keeps both views identical.
    A single trailing slash is legitimate.
    """
    if "\\" in path:
        return True
    segments = path[:-1].split("/") if path.endswith("/") else path.split("/")
    return any(seg in ("", ".", "..") for seg in segments) and path != ""


def _personal_mcp_blocked(platform: Any, principal: Principal, method: str, path: str, body: bytes) -> bool:
    """Registering MCP servers in the user's own worker is an admin power by default.

    A stdio MCP server runs an arbitrary command in the user's home, so only the
    master (or a group with ``can_personal_mcp``) may touch ``/mcp/config*``,
    ``/mcp/test`` or the ``mcp`` branch of ``PATCH /config``. Admin-defined servers
    arrive through ``/admin/connections`` instead.
    """
    hit = bool(_MCP_WRITE_RE.match(path))
    if not hit and method in ("PATCH", "PUT", "POST") and path.rstrip("/") == "config" and body:
        try:
            parsed = json.loads(body)
            hit = isinstance(parsed, dict) and "mcp" in parsed
        except ValueError:
            hit = False
    if not hit or principal.role == "master":  # cheap path first: most requests are not MCP writes
        return False
    user = platform.store.get_user(principal.user_id)
    plan = platform.store.get_plan(str((user or {}).get("plan_id") or ""))
    from .capabilities import flag_allowed

    return not flag_allowed(plan, "can_personal_mcp")


@router.api_route(
    "/api/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
)
async def proxy_to_worker(path: str, request: Request):
    platform = request.app.state.platform
    principal = _principal(request)
    supervisor = platform.supervisor
    if _path_is_ambiguous(path):
        return JSONResponse({"detail": "invalid path"}, status_code=400)
    # ``/internal/*`` on the worker is the gateway's own control plane (connections overlay,
    # shared-folder mounts, credentials): it has no auth of its own, so a user must never reach it.
    if path.split("/", 1)[0].lower() == "internal":
        return JSONResponse({"detail": "not found"}, status_code=404)
    # Body limit BEFORE waking the worker: Content-Length first,
    # and the streamed read enforces it (the client may lie about/omit the header).
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _MAX_BODY:
        return _too_large()
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > _MAX_BODY:
            return _too_large()
        chunks.append(chunk)
    body = b"".join(chunks)
    if _personal_mcp_blocked(platform, principal, request.method, path, body):
        return JSONResponse(
            {"detail": "MCP servers are managed by your admin (Admin > Connections)", "code": "master_only"},
            status_code=403,
        )
    try:
        handle = await supervisor.ensure(principal.user_id)
    except Exception as exc:
        return JSONResponse(
            {"detail": f"worker unavailable: {exc}"}, status_code=503
        )
    supervisor.touch(handle)
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _DROP_REQ}
    lang = _account_language(platform, principal.user_id)
    if lang:
        headers[_LANG_HEADER] = lang
    handle.active_streams += 1
    try:
        req = handle.client.build_request(
            request.method,
            f"/{path}",
            params=dict(request.query_params),
            content=body,
            headers=headers,
            timeout=_STREAM_TIMEOUT,
        )
        try:
            upstream = await handle.client.send(req, stream=True)
        except Exception as exc:
            return JSONResponse({"detail": f"worker unreachable: {exc}"}, status_code=503)

        async def relay() -> AsyncIterator[bytes]:
            try:
                async for chunk in upstream.aiter_raw():
                    supervisor.touch(handle)
                    yield chunk
            except httpx.TransportError as exc:
                # The worker died mid-stream (restart/eviction/crash): the
                # headers were already sent, so all we can do is end the body.
                # The SSE client reconnects on its own; raising this to ASGI only produces
                # "Exception in ASGI application" on every forced restart.
                log.info("worker stream ended abruptly (%s): %s", type(exc).__name__, exc)
            finally:
                with contextlib.suppress(Exception):
                    await upstream.aclose()
                handle.active_streams -= 1
                supervisor.touch(handle)

        resp_headers = {
            k: v for k, v in upstream.headers.items() if k.lower() not in _DROP_RESP
        }
        _reset_affinity_if_needed(
            platform, principal.user_id, request.method, path, upstream.status_code
        )
        return StreamingResponse(
            relay(),
            status_code=upstream.status_code,
            headers=resp_headers,
            background=None,
        )
    except Exception:
        handle.active_streams -= 1
        raise
