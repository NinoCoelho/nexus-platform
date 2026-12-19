# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Nível de raciocínio pedido pelo cliente para o turno corrente.

O core apenas repassa a intenção (header ``X-Nexus-Reasoning``); quem traduz
o nível para cada upstream é o gateway.
"""

from __future__ import annotations

from collections import OrderedDict
from contextvars import ContextVar
from typing import Any

REASONING_LEVELS = frozenset({"auto", "off", "low", "medium", "high", "max"})

CURRENT_REASONING: ContextVar[str | None] = ContextVar("CURRENT_REASONING", default=None)


def normalize_reasoning(value: Any) -> str | None:
    """Minúsculas e só níveis conhecidos; qualquer outra coisa vira None."""
    if not isinstance(value, str):
        return None
    level = value.strip().lower()
    return level if level in REASONING_LEVELS else None


# Último nível pedido por sessão: turnos sem cliente (segundo plano) herdam o
# que o usuário pediu por último naquela conversa. Em memória e limitado;
# perder o estado só faz o gateway usar o padrão (lado seguro). O estado do
# HITL parked é durável (coluna ``hitl_pending.reasoning``).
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
