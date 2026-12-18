"""Modo de chat do turno: ``auto`` (padrão, comportamento atual), ``plan`` ou ``execute``.

O valor vive num ``ContextVar`` task-local, como ``CURRENT_SESSION_ID``: é setado
em ``/chat/stream`` e herdado por sub-agentes (tasks filhas copiam o contexto).
Ausente/ inválido => ``auto``, de modo que nada muda para quem não usa os modos.
"""

from __future__ import annotations

from contextvars import ContextVar

MODES = ("auto", "plan", "execute")
DEFAULT_MODE = "auto"

CURRENT_MODE: ContextVar[str] = ContextVar("nexus_chat_mode", default=DEFAULT_MODE)


def normalize_mode(value: object) -> str:
    """Valor desconhecido cai em ``auto`` (fail-open para o comportamento atual)."""
    v = str(value or "").strip().lower()
    return v if v in MODES else DEFAULT_MODE


def current_mode() -> str:
    return normalize_mode(CURRENT_MODE.get())


def is_plan_mode() -> bool:
    return current_mode() == "plan"
