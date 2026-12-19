# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Saída parcial de tools de longa duração (``tool_progress``) rumo à UI.

O worker (proxy do bridge) recebe chunks do gateway enquanto o comando roda e
os entrega aqui; o app liga o ``sink`` ao bus de eventos da sessão. Sem sink
(testes, CLI) o proxy nem pede streaming — o comportamento é o de sempre.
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
    """Best-effort: um sink quebrado nunca derruba a tool."""
    if _SINK is None or not session_id:
        return
    try:
        _SINK(session_id, data)
    except Exception:  # noqa: BLE001
        pass
