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
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx


class GraphError(Exception):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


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

        ``retry_429`` (interactive callers only) waits ``Retry-After`` (capped) once.
        """
        token = await self._ensure_token()
        full = url if url.startswith("http") else f"{self.base}{url}"
        if not full.startswith(self.base):
            raise GraphError("URL outside the configured Graph")  # forged nextLink
        hdrs = {**(headers or {}), "Authorization": f"Bearer {token}"}
        for attempt in range(2 if retry_429 else 1):
            try:
                resp = await self._http.request(
                    method, full, json=json, content=content, headers=hdrs, follow_redirects=False,
                )
            except httpx.HTTPError as exc:
                raise GraphError(f"Graph unreachable: {type(exc).__name__}") from exc
            if resp.status_code != 429 or attempt:
                break
            try:
                wait = min(10.0, max(0.0, float(resp.headers.get("retry-after", "1"))))
            except ValueError:
                wait = 1.0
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
