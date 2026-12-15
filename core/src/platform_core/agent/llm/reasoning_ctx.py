"""Nível de raciocínio pedido pelo cliente para o turno corrente.

O core apenas repassa a intenção (header ``X-Nexus-Reasoning``); quem traduz
o nível para cada upstream é o gateway.
"""

from __future__ import annotations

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
