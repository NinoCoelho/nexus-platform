# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Ocupação de contexto de uma sessão — fonte ÚNICA de verdade.

Usada por ``GET /sessions/{id}/usage`` (polling da UI) e pelo evento SSE
``context`` (fim de turno / após compactação). Os dois TÊM de coincidir, por
isso a conta vive aqui e só aqui.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from ...agent.loop.overflow import known_context_window as _known_context_window

log = logging.getLogger(__name__)

# Cache do estimador: session_id -> (updated_at, tokens). Chaveado no
# ``updated_at`` da linha, então qualquer escrita de histórico invalida.
# Limitado; a UI só consulta a sessão que o usuário está olhando.
_CTX_ESTIMATE_CACHE: dict[str, tuple[str, int]] = {}
_CTX_ESTIMATE_CACHE_MAX = 128


async def cached_context_estimate(
    store: Any,
    session_id: str,
    updated_at: str,
    estimate_tokens: Any,
) -> int:
    """Tokens estimados do contexto da sessão, memoizados em ``updated_at``."""
    cached = _CTX_ESTIMATE_CACHE.get(session_id)
    if cached is not None and cached[0] == updated_at:
        return cached[1]
    session_obj = await asyncio.to_thread(store.get, session_id)
    tokens = (
        estimate_tokens(session_obj.history)
        if session_obj and session_obj.history
        else 0
    )
    if len(_CTX_ESTIMATE_CACHE) >= _CTX_ESTIMATE_CACHE_MAX:
        for stale in list(_CTX_ESTIMATE_CACHE)[: _CTX_ESTIMATE_CACHE_MAX // 4]:
            _CTX_ESTIMATE_CACHE.pop(stale, None)
    _CTX_ESTIMATE_CACHE[session_id] = (updated_at, tokens)
    return tokens


def configured_context_window(model: str) -> int:
    """Janela do modelo: ``[[models]]`` do config → overlay ``NEXUS_LLM_*`` →
    tabela conhecida. 0 quando ninguém sabe (o chamador aplica o fallback)."""
    from ...config_file import env_llm_context_window
    from ...config_file import load as load_config

    window = 0
    cfg = load_config()
    for entry in cfg.models:
        if entry.id == model or entry.model_name == model:
            window = int(entry.context_window or 0)
            break
    if window == 0 and model and model == os.environ.get("NEXUS_LLM_MODEL", ""):
        window = env_llm_context_window()
    if window == 0:
        # Plataforma: o gateway roteia QUALQUER nome (lógico, "strategy:*" ou
        # sessão sem modelo fixado) e informa a janela efetiva do grupo no
        # spawn. Vem ANTES da tabela por nome: "GLM+" casaria com a família
        # "glm" (128K) mesmo sendo um nome lógico. Sem isto o chat mostrava 32K
        # para sessões em automático (model vazio).
        window = env_llm_context_window()
    if window == 0:
        window = _known_context_window(model)
    return window


async def compute_context_usage(
    store: Any,
    session_id: str,
    model: str,
    updated_at: str,
    *,
    estimated_tokens: int | None = None,
) -> dict[str, Any]:
    """Campos de contexto do ``/usage``: janela, estimativa, pct e zona.

    ``estimated_tokens`` substitui a estimativa lida do banco — usado logo após
    uma compactação pré-turno, quando o histórico novo ainda não foi persistido.
    """
    context_window_tokens = 0
    estimated_context_tokens = 0
    context_pct = 0.0
    context_zone = "unknown"
    try:
        from ...agent.loop.overflow import effective_context_window
        from ...agent.loop.overflow import estimate_tokens as estimate_tokens_fn
        from ...agent.loop.zones import classify_zone

        context_window_tokens = configured_context_window(model)
        effective_window = effective_context_window(model, context_window_tokens)

        # A UI consulta isto a cada 8s. Recarregar e varrer o transcript
        # inteiro a cada poll é o mais caro de uma sessão longa ociosa,
        # então memoiza em ``updated_at``.
        if estimated_tokens is not None:
            estimated_context_tokens = int(estimated_tokens)
        else:
            estimated_context_tokens = await cached_context_estimate(
                store, session_id, updated_at, estimate_tokens_fn
            )
        if estimated_context_tokens:
            context_pct = round(
                min(estimated_context_tokens / effective_window, 1.0), 4
            )
            context_zone = classify_zone(estimated_context_tokens, effective_window)
    except Exception:
        log.debug("context-zone enrichment failed", exc_info=True)
    return {
        "context_window_tokens": context_window_tokens,
        "estimated_context_tokens": estimated_context_tokens,
        "context_pct": context_pct,
        "context_zone": context_zone,
    }


async def build_context_event(
    store: Any, session_id: str, *, estimated_tokens: int | None = None
) -> dict[str, Any] | None:
    """Payload do evento SSE ``context``; ``None`` se a sessão não existe."""
    row = await asyncio.to_thread(
        store._loom._db.execute,
        "SELECT model, updated_at FROM sessions WHERE id = ?",
        (session_id,),
    )
    row = row.fetchone()
    if not row:
        return None
    usage = await compute_context_usage(
        store, session_id, row[0] or "", row[1] or "",
        estimated_tokens=estimated_tokens,
    )
    return {
        "type": "context",
        "session_id": session_id,
        "estimated_context_tokens": usage["estimated_context_tokens"],
        "context_window_tokens": usage["context_window_tokens"],
        "pct": usage["context_pct"],
        "zone": usage["context_zone"],
    }
