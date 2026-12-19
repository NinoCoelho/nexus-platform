# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Reasoning level requested by the client for the current turn.

The core only forwards the intent (``X-Nexus-Reasoning`` header); the gateway is
what translates the level for each upstream.
"""

from __future__ import annotations

from collections import OrderedDict
from contextvars import ContextVar
from typing import Any

REASONING_LEVELS = frozenset({"auto", "off", "low", "medium", "high", "max"})

CURRENT_REASONING: ContextVar[str | None] = ContextVar("CURRENT_REASONING", default=None)


def normalize_reasoning(value: Any) -> str | None:
    """Lowercase and known levels only; anything else becomes None."""
    if not isinstance(value, str):
        return None
    level = value.strip().lower()
    return level if level in REASONING_LEVELS else None


# Last level requested per session: client-less turns (background) inherit what
# the user last asked for in that conversation. In-memory and bounded;
# losing the state only makes the gateway use the default (safe side). The
# parked HITL state is durable (``hitl_pending.reasoning`` column).
_MAX_SESSIONS = 512
_last_by_session: OrderedDict[str, str] = OrderedDict()


def remember_reasoning(session_id: str, level: str | None) -> None:
    if not session_id:
        return
    if level is None:
        _last_by_session.pop(session_id, None)
        return
    _last_by_session[session_id] = level
    _last_by_session.move_to_end(session_id)
    while len(_last_by_session) > _MAX_SESSIONS:
        _last_by_session.popitem(last=False)


def recall_reasoning(session_id: str) -> str | None:
    return _last_by_session.get(session_id) if session_id else None
