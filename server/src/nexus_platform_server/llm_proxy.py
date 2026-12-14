"""/internal/llm — proxy LLM do gateway (invariantes nº 2 e nº 11).

Workers NUNCA veem chaves: chamam este proxy com o token efêmero de
instância; o gateway injeta a chave do upstream (por env name no registry
de models), mede e reconcilia a quota. Estouro = 402 quota_exceeded —
NUNCA 429.

Resolução de modelo (política DB × platform.toml — decisiva, única):
- Tabela `models` VAZIA ⇒ espelha [[models]] do platform.toml (comportamento
  pré-DB; cobre bancos criados antes do catálogo no DB).
- DB POPULADO ⇒ o DB é a fonte da verdade; o toml é IGNORADO — inclusive um
  nome que só existe no toml resolve como unknown_model (404). O seed do
  boot (routes_models.seed_models_from_config) materializa o toml na tabela,
  então em produção o DB nasce populado.

Roteador por complexidade: com router_config.complex_enabled, pedidos SEM
model explícito (ou com "auto") passam por heurística local determinística
sobre as mensagens (route_is_complex — sem chamada LLM) e vão para
complex_model ou default_model. Model explícito real nunca é re-roteado.

Fallback: falha de transporte ou status >= 500 do upstream cai UMA vez no
fallback_model (quando configurado e diferente do modelo usado) com a MESMA
reserva de quota — o reconcile final usa os preços do modelo que atendeu.
Streaming: o retry só acontece enquanto nada chegou ao cliente (decisão no
send inicial / status); depois do primeiro chunk não há retry — erro no
meio do stream libera a reserva como antes.
"""

from __future__ import annotations

import json
import math
import os
import re
from typing import Any, AsyncIterator

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .capabilities import plan_flags
from .config import ModelEntry
from .quota import QuotaDecision

router = APIRouter(prefix="/internal/llm")

_DROP_REQ_HEADERS = {"authorization", "host", "content-length", "connection", "cookie"}

# Modelo cujo nome significa "deixa o gateway escolher" — reservado ao
# roteador; o CRUD de /admin/models o rejeita.
AUTO_MODEL = "auto"

# Heurística do roteador (porta enxuta do padrão de routing/auto.py do
# nexus): sinais de código, sinais de análise e prompt longo ⇒ complexo.
_COMPLEX_HINTS = (
    "analise",
    "análise",
    "compare",
    "por que",
    "design",
    "refator",
    "arquitetura",
    "trade-off",
    "revise",
)
_CODE_DECL_RE = re.compile(r"\b(?:def|class)\s+[A-Za-z_]\w*")
_CODE_PATH_RE = re.compile(
    r"\b[\w.-]+/[\w.-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|rb|php|c|cpp|h|sql)\b"
)
_LONG_PROMPT_CHARS = 2000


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


# --- catálogo: resolução DB → toml ------------------------------------------


def _entry_from_row(row: dict[str, Any]) -> ModelEntry:
    return ModelEntry(
        name=str(row["name"]),
        base_url=str(row["base_url"] or ""),
        api_key_env=str(row["api_key_env"] or ""),
        upstream_model=str(row["upstream_model"] or row["name"]),
        input_price_per_mtok=float(row["input_price"] or 0),
        output_price_per_mtok=float(row["output_price"] or 0),
        default=bool(row["is_default"]),
    )


def _toml_catalog(config: Any) -> list[dict[str, Any]]:
    """Espelho row-like do [[models]] do toml (DB vazio)."""
    return [
        {
            "name": e.name,
            "base_url": e.base_url,
            "api_key_env": e.api_key_env,
            "upstream_model": e.upstream_model,
            "input_price": e.input_price_per_mtok,
            "output_price": e.output_price_per_mtok,
            "is_default": e.default,
            "enabled": True,
        }
        for e in config.models.values()
    ]


def model_catalog(platform: Any) -> list[dict[str, Any]]:
    """Mesma política de resolve_model, em forma de lista: DB populado ⇒
    linhas do DB; vazio ⇒ espelho do toml. Consumida pelo seletor do usuário
    (/api/models) para nunca divergir do que o proxy de fato resolve."""
    rows = platform.store.list_models()
    if rows:
        return rows
    return _toml_catalog(platform.config)


def resolve_model(platform: Any, name: Any) -> ModelEntry | None:
    """Nome → ModelEntry. None/""/AUTO resolve para o default habilitado.
    DB populado é a verdade (toml ignorado) e STRICT: nome desconhecido ou
    desabilitado → None (404 no proxy) — nunca re-roteia silenciosamente um
    pedido explícito para o default (o worker percebe o rename). Já o
    espelho toml preserva a SEMÂNTICA LEGADA de config.model (unknown →
    default), então deployments não-semeados não mudam de comportamento."""
    rows = platform.store.list_models()
    if not rows:  # DB vazio ⇒ espelha o toml (config.model já trata default)
        return platform.config.model(name if isinstance(name, str) else None)
    enabled = [r for r in rows if r["enabled"]]
    if not isinstance(name, str) or not name or name == AUTO_MODEL:
        for row in enabled:
            if row["is_default"]:
                return _entry_from_row(row)
        return None
    for row in enabled:
        if row["name"] == name:
            return _entry_from_row(row)
    return None


def model_allowed(plan: dict[str, Any] | None, model_name: str) -> bool:
    """Gate do grupo: flags_json {"models": [...]} restringe o catálogo —
    lista ausente/vazia = todos permitidos. Função compartilhada pelo proxy
    (403 antes da quota) e pelo seletor do usuário (/api/models)."""
    allowed = plan_flags(plan).get("models")
    if isinstance(allowed, list) and allowed:
        return model_name in [str(m) for m in allowed]
    return True


# --- roteador por complexidade -----------------------------------------------


def _message_texts(messages: Any) -> str:
    if not isinstance(messages, list):
        return ""
    parts: list[str] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):  # multipart: junte os trechos textuais
            for piece in content:
                if isinstance(piece, dict) and isinstance(piece.get("text"), str):
                    parts.append(piece["text"])
    return "\n".join(parts)


def route_is_complex(messages: Any) -> bool:
    """Heurística determinística, sem LLM: código (fence, decl, path),
    pedido de análise ou prompt longo (> ~2000 chars) ⇒ modelo complexo."""
    text = _message_texts(messages)
    if not text:
        return False
    if len(text) > _LONG_PROMPT_CHARS:
        return True
    if "```" in text or _CODE_DECL_RE.search(text) or _CODE_PATH_RE.search(text):
        return True
    lowered = text.lower()
    return any(hint in lowered for hint in _COMPLEX_HINTS)


def _route_model_name(platform: Any, requested: Any, messages: Any) -> Any:
    """Nome alvo antes da resolução: explícito real passa direto; ausente/
    auto com roteador ligado escolhe complex×default pela heurística."""
    name = requested if isinstance(requested, str) and requested else None
    if name is not None and name != AUTO_MODEL:
        return name
    cfg = platform.store.get_router_config()
    if cfg and cfg["complex_enabled"]:
        target = (
            cfg["complex_model"] if route_is_complex(messages) else cfg["default_model"]
        )
        if target:
            return target
    return name  # None/auto → resolve para o default


# --- proxy -------------------------------------------------------------------


def _estimate(request_body: dict[str, Any], entry: ModelEntry) -> tuple[int, int, float]:
    """(est_input_tokens, est_output_tokens, est_usd) — reserva conservadora."""
    messages = request_body.get("messages", [])
    est_in = max(1, math.ceil(len(json.dumps(messages, default=str)) / 4))
    est_out = int(request_body.get("max_tokens") or 4096)
    est_usd = (
        est_in / 1e6 * entry.input_price_per_mtok
        + est_out / 1e6 * entry.output_price_per_mtok
    )
    return est_in, est_out, est_usd


def _actual_cost(entry: ModelEntry, input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens / 1e6 * entry.input_price_per_mtok
        + output_tokens / 1e6 * entry.output_price_per_mtok
    )


def _upstream_headers(entry: ModelEntry) -> dict[str, str]:
    # api_key_env é o NOME da env var — a chave nunca trafega em config.
    return {"Authorization": f"Bearer {os.environ.get(entry.api_key_env, '')}"}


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

    user = platform.store.get_user(user_id)
    plan = platform.store.get_plan(user["plan_id"]) if user else None

    messages = body.get("messages", [])
    name = _route_model_name(platform, body.get("model"), messages)
    entry = resolve_model(platform, name)
    if entry is None:
        return _err(404, f"unknown model: {name!r}", "unknown_model")

    # Gate de modelo por grupo: flags_json {"models": [...]} restringe o
    # catálogo — lista ausente/vazia = todos permitidos. Checa ANTES da
    # quota: um modelo negado nunca reserva nem consome.
    if not model_allowed(plan, entry.name):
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

    # Fallback: candidato resolvido e permitido para o grupo — um modelo
    # negado nunca executa, nem via retry. Comparação por NOME (o mesmo
    # modelo resolvido de novo não é um fallback real).
    fb_entry = None
    cfg = platform.store.get_router_config()
    fb_name = cfg.get("fallback_model") if cfg else None
    candidate = resolve_model(platform, fb_name) if fb_name else None
    if (
        candidate is not None
        and candidate.name != entry.name
        and model_allowed(plan, candidate.name)
    ):
        fb_entry = candidate

    def _reconcile(used: ModelEntry, input_tokens: int, output_tokens: int) -> None:
        # A reserva é a est do pedido ORIGINAL (mesma reserva, sem double-
        # booking); o custo real usa os preços de quem atendeu.
        platform.quota.reconcile(
            user_id,
            est_usd,
            _actual_cost(used, input_tokens, output_tokens),
            model=used.name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    def _release() -> None:
        platform.quota.release(user_id, est_usd)

    client: httpx.AsyncClient = platform.upstream_client

    if not body.get("stream"):
        kind, payload = await _post_once(client, body, entry)
        if kind == "transport" or (kind == "http" and payload.status_code >= 500):
            if fb_entry is not None:  # retry ÚNICO — nunca mais que um
                entry = fb_entry
                kind, payload = await _post_once(client, body, entry)
        if kind == "transport":
            _release()
            return _err(502, "upstream provider unreachable", "upstream_error")
        if kind == "http":
            _release()
            return Response(
                content=payload.content,
                status_code=payload.status_code,
                media_type=payload.headers.get("content-type", "application/json"),
            )
        data = payload
        usage = data.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or est_in)
        out_tok = int(usage.get("completion_tokens") or est_out)
        _reconcile(entry, in_tok, out_tok)
        return JSONResponse(data, status_code=200)

    # --- streaming -----------------------------------------------------
    # O retry só vale enquanto a falha é detectada antes do primeiro chunk
    # chegar ao cliente (send inicial ou status não-200). Depois do 200 o
    # stream segue — erro no meio libera a reserva, sem duplicar chunks.
    kind, payload = await _open_once(client, body, entry)
    retriable = fb_entry is not None and (
        kind == "transport" or (kind == "http" and payload.status_code >= 500)
    )
    if retriable:
        if kind == "http":
            await _drain(payload)
        entry = fb_entry
        kind, payload = await _open_once(client, body, entry)
    if kind == "transport":
        _release()
        return _err(502, "upstream provider unreachable", "upstream_error")
    if kind == "http":
        content = await payload.aread()
        await payload.aclose()
        _release()
        return Response(
            content=content,
            status_code=payload.status_code,
            media_type=payload.headers.get("content-type", "application/json"),
        )

    async def metered_stream(upstream: httpx.Response) -> AsyncIterator[bytes]:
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
                _reconcile(entry, in_tok, out_tok)
            else:
                _release()

    return StreamingResponse(
        metered_stream(payload),
        status_code=200,
        media_type="text/event-stream",
        headers={"cache-control": "no-store"},
    )


async def _post_once(
    client: httpx.AsyncClient, body: dict[str, Any], entry: ModelEntry
) -> tuple[str, Any]:
    """Uma tentativa não-streaming: ("ok", data) | ("http", Response) |
    ("transport", None)."""
    payload = {**body, "model": entry.upstream_model}
    try:
        resp = await client.post(
            f"{entry.base_url}/chat/completions", json=payload, headers=_upstream_headers(entry)
        )
    except Exception:
        return "transport", None
    if resp.status_code != 200:
        return "http", resp
    return "ok", resp.json()


async def _open_once(
    client: httpx.AsyncClient, body: dict[str, Any], entry: ModelEntry
) -> tuple[str, Any]:
    """Abre o stream upstream: ("ok", Response aberto) | ("http", Response) |
    ("transport", None)."""
    req = client.build_request(
        "POST",
        f"{entry.base_url}/chat/completions",
        json={**body, "model": entry.upstream_model},
        headers=_upstream_headers(entry),
        timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=60.0),
    )
    try:
        upstream = await client.send(req, stream=True)
    except Exception:
        return "transport", None
    if upstream.status_code != 200:
        return "http", upstream
    return "ok", upstream


async def _drain(resp: httpx.Response) -> None:
    """Consome e fecha uma resposta de erro antes de retentar — devolve a
    conexão ao pool em vez de vazar o stream aberto."""
    try:
        await resp.aread()
    except Exception:
        pass
    await resp.aclose()
