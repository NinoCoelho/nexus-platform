# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Modo de chat do turno: ``auto`` (padrão, comportamento atual), ``plan`` ou ``execute``.

O valor vive num ``ContextVar`` task-local, como ``CURRENT_SESSION_ID``: é setado
em ``/chat/stream`` e herdado por sub-agentes (tasks filhas copiam o contexto).
Ausente/ inválido => ``auto``, de modo que nada muda para quem não usa os modos.
"""

from __future__ import annotations

from contextvars import ContextVar

# ``execute`` is a per-turn flag only (the web sends it for the one turn that runs an
# approved plan); it is never persisted. Persisted/selectable values: PERSISTED_MODES.
MODES = ("auto", "plan", "execute")
PERSISTED_MODES = ("auto", "plan")
DEFAULT_MODE = "auto"

CURRENT_MODE: ContextVar[str] = ContextVar("nexus_chat_mode", default=DEFAULT_MODE)


def normalize_mode(value: object) -> str:
    """Valor desconhecido cai em ``auto`` (fail-open para o comportamento atual)."""
    v = str(value or "").strip().lower()
    return v if v in MODES else DEFAULT_MODE


def persisted_mode(value: object) -> str:
    """Value safe to store: a legacy/transient ``execute`` reads as ``auto``."""
    v = normalize_mode(value)
    return v if v in PERSISTED_MODES else DEFAULT_MODE


def current_mode() -> str:
    return normalize_mode(CURRENT_MODE.get())


def is_plan_mode() -> bool:
    return current_mode() == "plan"
