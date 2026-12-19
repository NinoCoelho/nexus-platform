# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/api/{path} — proxy HTTP/SSE do gateway para o worker do usuário (UDS).

O worker roda o app nexus completo (HOME redirecionado); o gateway autentica
o usuário (JWT/device), garante o worker e repassa o tráfego — chat SSE,
sessões, vault, tudo. Nenhuma regra de negócio do nexus aqui.
"""

from __future__ import annotations

import contextlib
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
    # vem só da conta autenticada (abaixo) — nunca do cliente
    "x-nexus-lang",
    # proxies externos (tailscale serve, cloudflared…): o worker rejeita request
    # com x-forwarded-*/forwarded (401 incondicional — política do motor single-
    # user). O gateway é o único hop entre browser e worker; header de proxy
    # externo não vaza pra dentro.
    "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host",
    "x-forwarded-port", "x-forwarded-server", "forwarded",
    # cloudflared/edge: cf-* e cdn-loop chegam do túnel Cloudflare e
    # disparam a política "proxy headers -> 401" do worker (cf-ray,
    # cf-connecting-ip). O gateway continua sendo o único hop autenticado.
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
    """Idioma da conta (``pt|en|es``) ou None (seguir o navegador / falha de leitura)."""
    try:
        user = platform.store.get_user(user_id)
    except Exception:  # noqa: BLE001 - idioma nunca derruba o proxy
        log.exception("proxy: falha ao ler idioma da conta")
        return None
    lang = (user or {}).get("language")
    return lang if lang in _ACCOUNT_LANGS else None


_CLEAR_CONTEXT_RE = re.compile(r"^sessions/([^/]+)/clear-context/?$")
_DELETE_SESSION_RE = re.compile(r"^sessions/([^/]+)/?$")


def _reset_affinity_if_needed(
    platform: Any, user_id: str, method: str, path: str, status: int
) -> None:
    """Limpar o contexto (ou apagar a sessão) recomeça a conversa: a afinidade de
    roteamento guardada vem do histórico que acabou de sumir. Sem isto, um
    "oi" depois de limpar herdaria o modelo caro de um pedido complexo antigo
    (a catraca nunca rebaixa dentro da sessão)."""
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


@router.api_route(
    "/api/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
)
async def proxy_to_worker(path: str, request: Request):
    platform = request.app.state.platform
    principal = _principal(request)
    supervisor = platform.supervisor
    # Limite de corpo ANTES de acordar o worker: Content-Length primeiro,
    # e a leitura em stream reforça (cliente pode mentir/omitir o header).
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
                # O worker caiu no meio do stream (reinício/eviction/crash): os
                # cabeçalhos já foram enviados, então só dá para encerrar o corpo.
                # O cliente SSE reconecta sozinho; subir isto ao ASGI só gera
                # "Exception in ASGI application" a cada reinício forçado.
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
