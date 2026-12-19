# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Desktop control requires a model with vision.

Without seeing the screen the agent would click blindly, so `desktop_observe`/`desktop_act` only run when the
TURN's model is `vision`. This module holds: the decision (``turn_has_vision``), the refusal message
(``refusal``, listing the configured vision models so the user can switch) and the memory of "this session
uses desktop" (``mark_session``/``session_uses_desktop``), which the auto router uses to keep
follow-up turns ("now click save") on a vision model.
"""

from __future__ import annotations

import json
import logging
import os
import threading

log = logging.getLogger(__name__)

DESKTOP_TOOLS = frozenset({"desktop_observe", "desktop_act"})

_lock = threading.Lock()
_sessions: dict[str, None] = {}  # simple LRU (dict preserves insertion order)
_MAX_SESSIONS = 512


def mark_session(session_id: str) -> None:
    if not session_id:
        return
    with _lock:
        _sessions.pop(session_id, None)
        _sessions[session_id] = None
        while len(_sessions) > _MAX_SESSIONS:
            _sessions.pop(next(iter(_sessions)))


def session_uses_desktop(session_id: str) -> bool:
    with _lock:
        return session_id in _sessions


def _config():
    try:
        from .config_file import load

        return load()
    except Exception:  # noqa: BLE001 — no config: fall back to the catalog only
        return None


def _upstream_name(model_id: str, cfg) -> str:
    """id configurado → nome do modelo no provedor (a chave de capacidade)."""
    for m in getattr(cfg, "models", None) or []:
        if model_id in (m.id, m.model_name):
            return m.model_name
    return model_id


def turn_model_name() -> str:
    from .agent.context import current_chosen_model

    cfg = _config()
    chosen = current_chosen_model(fallback=None)
    default = getattr(getattr(cfg, "agent", None), "default_model", "") if cfg else ""
    model_id = chosen or default or os.environ.get("NEXUS_LLM_MODEL", "")
    return _upstream_name(model_id, cfg) if model_id else ""


def has_vision(model_name: str) -> bool:
    from .providers.catalog import capabilities_for_model_name

    return bool(model_name) and "vision" in capabilities_for_model_name(model_name)


_ROUTED = {"", "auto", "_env/default"}


def gateway_vision_models() -> list[str] | None:
    """Vision models declared by the gateway (``NEXUS_LLM_VISION_MODELS``, JSON).

    On the platform the gateway is the authority: the model table's `vision` flag, not the core
    catalog (which only knows provider names). ``None`` = no gateway (standalone)."""
    raw = os.environ.get("NEXUS_LLM_VISION_MODELS")
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return [str(x) for x in data] if isinstance(data, list) else []


def _gateway_decision(models: list[str]) -> bool:
    from .agent.context import current_chosen_model

    chosen = (current_chosen_model(fallback=None) or "").strip()
    if chosen.lower() in _ROUTED or chosen.lower().startswith("auto"):
        # the gateway picks the model: a turn with an image goes to a vision model (if any)
        return bool(models)
    return chosen.lower() in {m.lower() for m in models}


def turn_has_vision() -> bool:
    """O modelo do turno aceita imagens? Desconhecido → False (falha fechada)."""
    try:
        gw = gateway_vision_models()
        if gw is not None:
            return _gateway_decision(gw)
        return has_vision(turn_model_name())
    except Exception:  # noqa: BLE001
        log.exception("desktop_gate: could not resolve the turn model")
        return False


def vision_model_ids() -> list[str]:
    gw = gateway_vision_models()
    if gw is not None:
        return gw
    cfg = _config()
    out: list[str] = []
    for m in getattr(cfg, "models", None) or []:
        if getattr(m, "is_embedding_capable", False):
            continue
        if has_vision(m.model_name):
            out.append(m.id)
    return out


def refusal(tool: str) -> str:
    """Error JSON returned to the agent (nothing is captured or sent to the satellite)."""
    options = vision_model_ids()
    hint = f" Configured vision models: {', '.join(options)}." if options else " No vision model is configured."
    return json.dumps(
        {
            "ok": False,
            "error": {
                "code": "vision_model_required",
                "message": (
                    f"`{tool}` needs a model that can see images; the current model cannot."
                    f"{hint} Tell the user to switch this chat to one of them (or turn on auto "
                    "routing) and ask again. Do not try to work around it."
                ),
            },
        }
    )
