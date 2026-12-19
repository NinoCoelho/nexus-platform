# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Partial output of long-running tools (``tool_progress``) heading to the UI.

The worker (bridge proxy) receives chunks from the gateway while the command runs and
hands them over here; the app wires the ``sink`` to the session's event bus. Without a sink
(tests, CLI) the proxy doesn't even ask for streaming — behavior is as usual.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_SINK: Callable[[str, dict[str, Any]], None] | None = None


def set_sink(fn: Callable[[str, dict[str, Any]], None] | None) -> None:
    global _SINK
    _SINK = fn


def has_sink() -> bool:
    return _SINK is not None


def emit(session_id: str, data: dict[str, Any]) -> None:
    """Best-effort: a broken sink never takes the tool down."""
    if _SINK is None or not session_id:
        return
    try:
        _SINK(session_id, data)
    except Exception:  # noqa: BLE001
        pass
