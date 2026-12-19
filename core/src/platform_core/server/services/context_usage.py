# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A session's context occupancy — SINGLE source of truth.

Used by ``GET /sessions/{id}/usage`` (UI polling) and by the SSE ``context``
event (end of turn / after compaction). The two MUST match, which is
why the computation lives here and only here.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from ...agent.loop.overflow import known_context_window as _known_context_window

log = logging.getLogger(__name__)

# Cache do estimador: session_id -> (updated_at, tokens). Chaveado no
# ``updated_at`` of the row, so any history write invalidates.
# Bounded; the UI only queries the session the user is looking at.
_CTX_ESTIMATE_CACHE: dict[str, tuple[str, int]] = {}
_CTX_ESTIMATE_CACHE_MAX = 128


async def cached_context_estimate(
    store: Any,
    session_id: str,
    updated_at: str,
    estimate_tokens: Any,
) -> int:
    """Estimated context tokens of the session, memoized on ``updated_at``."""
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
    """Model window: config ``[[models]]`` → ``NEXUS_LLM_*`` overlay →
    known table. 0 when nobody knows (the caller applies the fallback)."""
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
        # Platform: the gateway routes ANY name (logical, "strategy:*" or
        # a session without a pinned model) and reports the group's effective window at
        # spawn. Comes BEFORE the by-name table: "GLM+" would match the "glm" family
        # (128K) even though it is a logical name. Without this the chat showed 32K
        # for automatic sessions (empty model).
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

    ``estimated_tokens`` replaces the estimate read from the database — used right after
    a pre-turn compaction, when the new history has not been persisted yet.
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
        # Reloading and scanning the whole transcript on every poll is the
        # costliest part for a long idle session, so memoize on ``updated_at``.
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
    """Payload of the SSE ``context`` event; ``None`` if the session does not exist."""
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
