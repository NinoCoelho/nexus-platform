"""/internal/llm — proxy LLM do gateway (invariantes nº 2 e nº 11).

Workers NUNCA veem chaves: chamam este proxy com o token efêmero de
instância; o gateway injeta a chave do upstream (por env name no registry
de models), mede e reconcilia a quota. Estouro = 402 quota_exceeded —
NUNCA 429.
"""

from __future__ import annotations

import json
import math
from typing import Any, AsyncIterator

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask  # noqa: F401 — reservado p/ reconcile pós-resposta

from .capabilities import plan_flags
from .quota import QuotaDecision

router = APIRouter(prefix="/internal/llm")

_DROP_REQ_HEADERS = {"authorization", "host", "content-length", "connection", "cookie"}


def _err(status: int, message: str, code: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code, **extra}},
        status_code=status,
    )


def _instance_handle(request: Request):
    """Autentica o token efêmero de instância. Header X-User-Id sozinho NÃO
    autentica nada — o metering não pode ser atribuído ao usuário errado.
    Retorna (handle, erro) — erro é JSONResponse pronta ou None."""
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    supervisor = request.app.state.platform.supervisor
    handle = supervisor.get_by_token(token) if token else None
    if handle is None:
        return None, _err(401, "invalid or missing worker instance token", "unauthorized")
    return handle, None


def _estimate(request_body: dict[str, Any], entry) -> tuple[int, int, float]:
    """(est_input_tokens, est_output_tokens, est_usd) — reserva conservadora."""
    messages = request_body.get("messages", [])
    est_in = max(1, math.ceil(len(json.dumps(messages, default=str)) / 4))
    est_out = int(request_body.get("max_tokens") or 4096)
    est_usd = (
        est_in / 1e6 * entry.input_price_per_mtok
        + est_out / 1e6 * entry.output_price_per_mtok
    )
    return est_in, est_out, est_usd


def _actual_cost(entry, input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens / 1e6 * entry.input_price_per_mtok
        + output_tokens / 1e6 * entry.output_price_per_mtok
    )


@router.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    platform = request.app.state.platform
    handle, auth_error = _instance_handle(request)
    if auth_error is not None:
        return auth_error
    user_id = handle.user_id
    try:
        body = await request.json()
    except Exception:
        return _err(400, "invalid JSON body", "invalid_request_error")

    entry = platform.config.model(body.get("model"))
    if entry is None:
        return _err(404, f"unknown model: {body.get('model')!r}", "unknown_model")

    user = platform.store.get_user(user_id)
    plan = platform.store.get_plan(user["plan_id"]) if user else None
    # Gate de modelo por grupo: flags_json {"models": [...]} restringe o
    # catálogo — lista ausente/vazia = todos permitidos. Checa ANTES da
    # quota: um modelo negado nunca reserva nem consome.
    allowed_models = plan_flags(plan).get("models")
    if isinstance(allowed_models, list) and allowed_models and entry.name not in allowed_models:
        return _err(
            403,
            f"model not allowed for this group: {entry.name}",
            "model_not_allowed",
            detail={"model": entry.name},
        )
    est_in, est_out, est_usd = _estimate(body, entry)
    decision: QuotaDecision = platform.quota.check_and_reserve(user_id, plan, est_usd)
    if not decision.allowed:
        return _err(
            402,
            f"quota exceeded ({decision.gate} gate) — resets left: {decision.resets_left}",
            "quota_exceeded",
            detail={"gate": decision.gate, "resets_left": decision.resets_left},
        )

    upstream_payload = {**body, "model": entry.upstream_model}
    key = __import__("os").environ.get(entry.api_key_env, "")
    headers = {"Authorization": f"Bearer {key}"}
    client: httpx.AsyncClient = platform.upstream_client

    def _reconcile(input_tokens: int, output_tokens: int) -> None:
        platform.quota.reconcile(
            user_id,
            est_usd,
            _actual_cost(entry, input_tokens, output_tokens),
            model=entry.name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    def _release() -> None:
        platform.quota.release(user_id, est_usd)

    if not body.get("stream"):
        try:
            resp = await client.post(
                f"{entry.base_url}/chat/completions", json=upstream_payload, headers=headers
            )
        except Exception:
            _release()
            return _err(502, "upstream provider unreachable", "upstream_error")
        if resp.status_code != 200:
            _release()
            return Response(
                content=resp.content,
                status_code=resp.status_code,
                media_type=resp.headers.get("content-type", "application/json"),
            )
        data = resp.json()
        usage = data.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or est_in)
        out_tok = int(usage.get("completion_tokens") or est_out)
        _reconcile(in_tok, out_tok)
        return JSONResponse(data, status_code=200)

    # --- streaming -----------------------------------------------------
    req = client.build_request(
        "POST",
        f"{entry.base_url}/chat/completions",
        json=upstream_payload,
        headers=headers,
        timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=60.0),
    )
    try:
        upstream = await client.send(req, stream=True)
    except Exception:
        _release()
        return _err(502, "upstream provider unreachable", "upstream_error")
    if upstream.status_code != 200:
        content = await upstream.aread()
        await upstream.aclose()
        _release()
        return Response(
            content=content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type", "application/json"),
        )

    async def metered_stream() -> AsyncIterator[bytes]:
        buf = b""
        usage: dict[str, Any] | None = None
        completed = False
        try:
            async for chunk in upstream.aiter_bytes():
                buf += chunk
                if len(buf) > 1_000_000:
                    buf = buf[-262_144:]  # só a cauda interessa (usage vem no fim)
                yield chunk
            completed = True
        finally:
            await upstream.aclose()
            if completed:
                for line in buf.split(b"\n"):
                    line = line.strip()
                    if not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == b"[DONE]":
                        continue
                    try:
                        obj = json.loads(payload)
                    except Exception:
                        continue
                    if isinstance(obj, dict) and obj.get("usage"):
                        usage = obj["usage"]
                in_tok = int((usage or {}).get("prompt_tokens") or est_in)
                out_tok = int((usage or {}).get("completion_tokens") or est_out)
                _reconcile(in_tok, out_tok)
            else:
                _release()

    return StreamingResponse(
        metered_stream(),
        status_code=200,
        media_type="text/event-stream",
        headers={"cache-control": "no-store"},
    )
