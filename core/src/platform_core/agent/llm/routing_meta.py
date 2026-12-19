# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Metadados de roteamento do gateway, coletados por turno.

O gateway (llm_proxy) responde cada chamada com headers ``X-Nexus-*``. O
provider OpenAI-compat chama ``record(headers)`` a cada resposta; quem inicia o
turno chama ``begin_turn()`` e, ao final, anexa ``summary()`` ao evento ``done``.
Sem ``begin_turn()`` (ou sem headers ``X-Nexus-*``) nada é gravado.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Callable, Mapping

_CALLS: ContextVar[list[dict[str, Any]] | None] = ContextVar("NEXUS_ROUTING_CALLS", default=None)
# Estado mutável do turno (compartilhado com tasks filhas): notificador + "já avisou".
_STATE: ContextVar[dict[str, Any] | None] = ContextVar("NEXUS_ROUTING_STATE", default=None)


def begin_turn(notify: Callable[[dict[str, Any]], None] | None = None) -> None:
    """Abre um coletor novo e isolado para o turno corrente.

    ``notify`` (opcional) é chamado UMA vez, na primeira resposta do gateway,
    com a classificação do turno — antes do primeiro token. Falhas são ignoradas.
    """
    _CALLS.set([])
    _STATE.set({"notify": notify, "fired": False})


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
            "tier": get("x-nexus-tier"),
            "domain": get("x-nexus-domain"),
        }
    except Exception:  # noqa: BLE001 — telemetria nunca derruba a chamada
        return
    if any(v is not None for v in call.values()):
        calls.append(call)
        _notify_once(call)


def _notify_once(call: dict[str, Any]) -> None:
    st = _STATE.get()
    if not st or st.get("fired") or not st.get("notify"):
        return
    if not (call.get("tier") or call.get("domain")):
        return
    st["fired"] = True
    try:
        st["notify"]({
            "tier": call.get("tier"),
            "domain": call.get("domain"),
            "source": call.get("source"),
            "reasoning": call.get("reasoning"),
        })
    except Exception:  # noqa: BLE001 — dica de UI nunca derruba o turno
        pass


def summary() -> dict[str, Any] | None:
    """Resumo do turno, ou None se nenhuma chamada trouxe headers do gateway."""
    calls = _CALLS.get()
    if not calls:
        return None
    last = calls[-1]
    attempts = sum(c["attempts"] or 0 for c in calls)
    out = {
        "calls": len(calls),
        "model": last["model"],
        "upstream_model": last["upstream_model"],
        "source": last["source"],
        "attempts": attempts,
        "cost_estimate_usd": sum(c["cost"] or 0.0 for c in calls),
        "reasoning_effective": last["reasoning"],
        "escalated": any((c["attempts"] or 0) > 1 for c in calls),
    }
    # Classificação do turno: só quando o gateway informou (contrato antigo intacto).
    for k in ("tier", "domain"):
        if last.get(k):
            out[k] = last[k]
    return out
