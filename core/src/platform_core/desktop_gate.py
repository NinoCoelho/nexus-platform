"""Controle do desktop exige um modelo com vision.

Sem ver a tela o agente clicaria às cegas, então `desktop_observe`/`desktop_act` só rodam quando o
modelo DO TURNO é `vision`. Aqui ficam: a decisão (``turn_has_vision``), a mensagem de recusa
(``refusal``, com os modelos vision configurados para o usuário trocar) e a memória de "esta sessão
usa desktop" (``mark_session``/``session_uses_desktop``), que o roteador automático usa para manter
os turnos seguintes ("agora clique em salvar") num modelo com vision.
"""

from __future__ import annotations

import json
import logging
import os
import threading

log = logging.getLogger(__name__)

DESKTOP_TOOLS = frozenset({"desktop_observe", "desktop_act"})

_lock = threading.Lock()
_sessions: dict[str, None] = {}  # LRU simples (dict preserva ordem de inserção)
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
    except Exception:  # noqa: BLE001 — sem config: segue só com o catálogo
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


def turn_has_vision() -> bool:
    """O modelo do turno aceita imagens? Desconhecido → False (falha fechada)."""
    try:
        return has_vision(turn_model_name())
    except Exception:  # noqa: BLE001
        log.exception("desktop_gate: não consegui resolver o modelo do turno")
        return False


def vision_model_ids() -> list[str]:
    cfg = _config()
    out: list[str] = []
    for m in getattr(cfg, "models", None) or []:
        if getattr(m, "is_embedding_capable", False):
            continue
        if has_vision(m.model_name):
            out.append(m.id)
    return out


def refusal(tool: str) -> str:
    """JSON de erro devolvido ao agente (nada é capturado nem enviado ao satélite)."""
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
