# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Cliente mínimo do Microsoft Graph (app-only) — compartilhado pelo conector
SharePoint e pelo job de diretório do OIDC.

O `httpx.AsyncClient` é injetado (testes passam um MockTransport); o token
fica só em memória do processo e NUNCA é logado. O segredo do app vem da
credencial org (write-only) resolvida pelo chamador.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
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
    ) -> None:
        self._http = client
        self._tenant = tenant
        self._client_id = client_id
        self._secret = client_secret
        self._login_host = login_host.rstrip("/")
        self.base = graph_base.rstrip("/")
        self._token = ""
        self._expires = 0.0

    async def _ensure_token(self) -> str:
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
            # corpo do IdP pode ecoar detalhes; só o status sai daqui
            raise GraphError(f"app-only token rejected (HTTP {resp.status_code})", resp.status_code)
        data = resp.json()
        token = str(data.get("access_token") or "")
        if not token:
            raise GraphError("resposta de token sem access_token")
        self._token = token
        self._expires = time.monotonic() + int(data.get("expires_in") or 3600)
        return token

    async def request(self, method: str, url: str, *, json: Any = None) -> httpx.Response:
        """`url` relativa à base do Graph ou absoluta (nextLink/deltaLink)."""
        token = await self._ensure_token()
        full = url if url.startswith("http") else f"{self.base}{url}"
        if not full.startswith(self.base):
            raise GraphError("URL fora do Graph configurado")  # nextLink forjado
        try:
            resp = await self._http.request(
                method, full, json=json, headers={"Authorization": f"Bearer {token}"},
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise GraphError(f"Graph unreachable: {type(exc).__name__}") from exc
        return resp

    async def download(self, url: str, max_bytes: int) -> bytes:
        """Conteúdo de arquivo. O Graph responde 302 para uma URL pré-assinada
        de outro host: seguimos A MÃO e SEM o header Authorization (o token do
        app não pode vazar para o CDN)."""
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

    async def get_json(self, url: str) -> dict[str, Any]:
        resp = await self.request("GET", url)
        if resp.status_code != 200:
            raise GraphError(f"Graph HTTP {resp.status_code}", resp.status_code)
        data = resp.json()
        return data if isinstance(data, dict) else {}

    async def pages(self, url: str) -> AsyncIterator[dict[str, Any]]:
        """Itera páginas OData seguindo @odata.nextLink."""
        nxt: str | None = url
        guard = 0
        while nxt and guard < 10000:
            guard += 1
            page = await self.get_json(nxt)
            yield page
            nxt = page.get("@odata.nextLink")
