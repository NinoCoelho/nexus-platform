# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Chat mode for the turn: ``auto`` (default, current behavior), ``plan`` or ``execute``.

The value lives in a task-local ``ContextVar``, like ``CURRENT_SESSION_ID``: it is set
in ``/chat/stream`` and inherited by sub-agents (child tasks copy the context).
Missing/invalid => ``auto``, so nothing changes for those who don't use the modes.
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
    """Unknown value falls back to ``auto`` (fail-open to current behavior)."""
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
