# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""HTTP client for the Google APIs, acting as one connected account.

Callers name a *service* and a path, never a URL, so the token can only go to the hosts
below; redirects are not followed. Google's error bodies stay here: only a short reason
code (validated shape) leaves, for logs and for messages an admin can act on.
"""

from __future__ import annotations

import asyncio
import json as _json
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from .m365_ops import OpError

HOSTS = {
    "gmail": "https://gmail.googleapis.com/gmail/v1/users/me",
    "calendar": "https://www.googleapis.com/calendar/v3",
    "drive": "https://www.googleapis.com/drive/v3",
    "upload": "https://www.googleapis.com/upload/drive/v3",
    "sheets": "https://sheets.googleapis.com/v4",
    "tasks": "https://tasks.googleapis.com/tasks/v1",
    "people": "https://people.googleapis.com/v1",
    "chat": "https://chat.googleapis.com/v1",
}
_REASON_RE = re.compile(r"^[A-Za-z_]{1,64}$")
_BUSY = {"rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED", "RESOURCE_EXHAUSTED"}
_API_OFF = {"accessNotConfigured", "SERVICE_DISABLED"}
_NO_SCOPE = {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}
MAX_JSON_BYTES = 30 * 1_048_576


class GoogleOpError(OpError):
    """``code`` is machine-readable (empty = nothing specific); the message is ours."""

    def __init__(self, message: str, status: int = 400, code: str = "", reason: str = "") -> None:
        super().__init__(message, status, reason)
        self.code = code


def _reasons(body: bytes) -> list[str]:
    """Reason codes of a Google error body (old ``errors[]`` and new ``details[]`` shapes)."""
    try:
        err = _json.loads(body)["error"]
        found = [e.get("reason") for key in ("errors", "details") for e in err.get(key) or []] + [err.get("status")]
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    return [r for r in found if isinstance(r, str) and _REASON_RE.match(r)]


def _error(status: int, reasons: list[str]) -> GoogleOpError:
    reason, found = (reasons or [""])[0], set(reasons)
    if found & _API_OFF:
        return GoogleOpError(
            "this Google API is not enabled in the server's Google Cloud project; ask the administrator",
            403, "api_not_enabled", reason)
    if status == 429 or found & _BUSY:
        return GoogleOpError("Google is throttling; try again shortly", 429, "busy", reason)
    if found & _NO_SCOPE:
        return GoogleOpError("permission not granted; the user must reconnect this Google account",
                             403, "scope_not_granted", reason)
    message = {
        400: "Google rejected the request (check the arguments)",
        401: "Google session invalid; reconnect this account",
        403: "not allowed by Google",
        404: "not found (or no access)",
        409: "conflict: it already exists or was changed",
        410: "it no longer exists",
    }.get(status, f"Google error (HTTP {status})")
    return GoogleOpError(message, 502 if status >= 500 or status < 400 else status, reason=reason)


class GoogleClient:
    def __init__(
        self, http: httpx.AsyncClient, token: Callable[[], Awaitable[str]], account: dict[str, Any],
        *, max_bytes: int = 10 * 1_048_576,
    ) -> None:
        self._http = http
        self._token = token
        self.email = str(account.get("email") or "")
        self.hd = str(account.get("hd") or "")  # Workspace domain; "" = consumer account
        self.max_bytes = max_bytes

    async def _send(
        self, method: str, service: str, path: str, *, params: Any, json: Any, content: bytes | None,
        headers: dict[str, str] | None, cap: int,
    ) -> tuple[int, bytes, str]:
        if not path.startswith("/") or {".", ".."} & set(path.split("/")):  # quoting keeps dots
            raise GoogleOpError("invalid path")
        hdrs = {**(headers or {}), "Authorization": f"Bearer {await self._token()}"}
        try:
            async with self._http.stream(
                method, HOSTS[service] + path, params=params, json=json, content=content, headers=hdrs,
                follow_redirects=False,
            ) as resp:
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > cap:
                        raise GoogleOpError("above the size limit", 413, "too_large")
                return resp.status_code, bytes(body), resp.headers.get("retry-after", "1")
        except httpx.HTTPError as exc:
            raise GoogleOpError("Google unreachable", 502, "unreachable", type(exc).__name__) from exc

    async def raw(
        self, method: str, service: str, path: str, *, params: Any = None, json: Any = None,
        content: bytes | None = None, headers: dict[str, str] | None = None, cap: int = MAX_JSON_BYTES,
    ) -> bytes:
        for attempt in (0, 1):
            status, body, wait = await self._send(
                method, service, path, params=params, json=json, content=content, headers=headers, cap=cap)
            if 200 <= status < 300:
                return body
            error = _error(status, _reasons(body))
            if attempt or error.code != "busy" or method != "GET":  # writes are never repeated blindly
                raise error
            try:
                delay = min(10.0, max(0.0, float(wait)))
            except ValueError:
                delay = 1.0
            await asyncio.sleep(delay)
        raise AssertionError("unreachable")

    async def call(self, method: str, service: str, path: str, **kw: Any) -> dict[str, Any]:
        body = await self.raw(method, service, path, **kw)
        try:
            data = _json.loads(body) if body else {}
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    async def get(self, service: str, path: str, **params: Any) -> dict[str, Any]:
        return await self.call("GET", service, path, params={k: v for k, v in params.items() if v is not None})

    async def download(self, service: str, path: str, **params: Any) -> bytes:
        return await self.raw("GET", service, path, params=params, cap=self.max_bytes)
