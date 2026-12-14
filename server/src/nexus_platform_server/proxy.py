"""/api/{path} — proxy HTTP/SSE do gateway para o worker do usuário (UDS).

O worker roda o app nexus completo (HOME redirecionado); o gateway autentica
o usuário (JWT/device), garante o worker e repassa o tráfego — chat SSE,
sessões, vault, tudo. Nenhuma regra de negócio do nexus aqui.
"""

from __future__ import annotations

from typing import AsyncIterator

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .auth import Principal

router = APIRouter()

_DROP_REQ = {"authorization", "host", "content-length", "connection", "cookie", "accept-encoding"}
_DROP_RESP = {"content-length", "transfer-encoding", "connection", "content-encoding", "keep-alive"}

_MAX_BODY = 32 * 1024 * 1024  # 32 MiB


def _too_large() -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": "payload_too_large",
                "message": "corpo da requisição excede o limite de 32 MiB",
            }
        },
        status_code=413,
    )


_STREAM_TIMEOUT = httpx.Timeout(connect=10.0, read=None, write=60.0, pool=60.0)


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="unauthorized")
    return principal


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
            finally:
                await upstream.aclose()
                handle.active_streams -= 1
                supervisor.touch(handle)

        resp_headers = {
            k: v for k, v in upstream.headers.items() if k.lower() not in _DROP_RESP
        }
        return StreamingResponse(
            relay(),
            status_code=upstream.status_code,
            headers=resp_headers,
            background=None,
        )
    except Exception:
        handle.active_streams -= 1
        raise
