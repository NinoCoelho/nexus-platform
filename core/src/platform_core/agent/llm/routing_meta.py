"""Metadados de roteamento do gateway, coletados por turno.

O gateway (llm_proxy) responde cada chamada com headers ``X-Nexus-*``. O
provider OpenAI-compat chama ``record(headers)`` a cada resposta; quem inicia o
turno chama ``begin_turn()`` e, ao final, anexa ``summary()`` ao evento ``done``.
Sem ``begin_turn()`` (ou sem headers ``X-Nexus-*``) nada é gravado.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Mapping

_CALLS: ContextVar[list[dict[str, Any]] | None] = ContextVar("NEXUS_ROUTING_CALLS", default=None)


def begin_turn() -> None:
    """Abre um coletor novo e isolado para o turno corrente."""
    _CALLS.set([])


def _num(raw: str | None, cast: Any) -> Any:
    try:
        return cast(raw) if raw not in (None, "") else None
    except (TypeError, ValueError):
        return None


def record(headers: Mapping[str, str]) -> None:
    """Grava os headers X-Nexus-* de uma resposta; ignora o que não vier deles."""
    calls = _CALLS.get()
    if calls is None:
        return
    try:
        get = headers.get
        call = {
            "model": get("x-nexus-model"),
            "upstream_model": get("x-nexus-upstream-model"),
            "source": get("x-nexus-route-source"),
            "attempts": _num(get("x-nexus-attempts"), int),
            "cost": _num(get("x-nexus-cost-estimate"), float),
            "reasoning": get("x-nexus-reasoning-effective"),
        }
    except Exception:  # noqa: BLE001 — telemetria nunca derruba a chamada
        return
    if any(v is not None for v in call.values()):
        calls.append(call)


def summary() -> dict[str, Any] | None:
    """Resumo do turno, ou None se nenhuma chamada trouxe headers do gateway."""
    calls = _CALLS.get()
    if not calls:
        return None
    last = calls[-1]
    attempts = sum(c["attempts"] or 0 for c in calls)
    return {
        "calls": len(calls),
        "model": last["model"],
        "upstream_model": last["upstream_model"],
        "source": last["source"],
        "attempts": attempts,
        "cost_estimate_usd": sum(c["cost"] or 0.0 for c in calls),
        "reasoning_effective": last["reasoning"],
        "escalated": any((c["attempts"] or 0) > 1 for c in calls),
    }
