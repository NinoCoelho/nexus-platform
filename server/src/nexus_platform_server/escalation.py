# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Escada de escalonamento do proxy LLM (NAIE 3.2) — planejador puro, sem I/O.

`plan_attempts` devolve a sequência ORDENADA de tentativas possíveis; quem
executa (llm_proxy) percorre a lista e só avança enquanto a falha for
retentável (`retriable_failure`). A escada:

  1. primary             — o modelo resolvido;
  2. same_model_retry    — UMA repetição do primário (transporte/5xx/429);
  3. fallback            — o fallback configurado/ranqueado (allow_fallback);
  4. escalation          — melhor candidato restante do ranking `performance`
                           ainda não tentado, com um nível de raciocínio acima.

Regras duras: nunca passa de `max_total` tentativas; um modelo nunca é tentado
duas vezes (exceto o único retry do primário); com `local_only` toda tentativa
é local — o que não for local é descartado, sem escalar para cloud
(fail-closed). Os filtros de elegibilidade (grupo, routing_enabled, visão,
contexto) são do CHAMADOR: `candidates_ranked` já vem de policies.rank."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

from .config import ModelEntry
from .model_caps import REASONING_LEVELS

DEFAULT_MAX_TOTAL = 4

PRIMARY = "primary"
SAME_MODEL_RETRY = "same_model_retry"
FALLBACK = "fallback"
ESCALATION = "escalation"

# escala completa de pedido, do mais barato ao mais caro; sem pedido/auto o
# ponto de partida presumido é "medium" (padrão dos modelos que raciocinam)
_SCALE = ("off", *REASONING_LEVELS)
_DEFAULT_BASE = "medium"


@dataclass(frozen=True)
class Attempt:
    entry: ModelEntry
    reasoning_override: str | None  # só na escalation; None = usa o pedido
    kind: str  # primary | same_model_retry | fallback | escalation


def retriable_failure(status: int | None) -> bool:
    """A falha autoriza a PRÓXIMA tentativa? None = erro de transporte.
    Só transporte, 5xx e 429; qualquer outro 4xx é erro do pedido (repetir não
    muda nada) e segue direto ao cliente."""
    if status is None:
        return True
    return status >= 500 or status == 429


def escalated_reasoning(requested: str | None, entry: ModelEntry) -> str | None:
    """Um nível acima do pedido, limitado ao máximo que o modelo declara.
    None = não há como subir (modelo sem raciocínio, ou já no teto)."""
    declared = [lv for lv in REASONING_LEVELS if lv in (entry.reasoning_levels or ())]
    if not declared:
        return None
    base_name = requested if requested in _SCALE else _DEFAULT_BASE
    base = _SCALE.index(base_name)
    target = min(base + 1, _SCALE.index(declared[-1]))
    return _SCALE[target] if target > base else None


def plan_attempts(
    primary: ModelEntry,
    fallback: ModelEntry | None,
    candidates_ranked: Sequence[ModelEntry],
    reasoning_requested: str | None,
    max_total: int = DEFAULT_MAX_TOTAL,
    *,
    local_only: bool = False,
    is_local: Callable[[ModelEntry], bool] | None = None,
) -> list[Attempt]:
    """Sequência de tentativas (ver docstring do módulo). `candidates_ranked`:
    elegíveis em ordem de preferência (ranking `performance`; `local` na
    estratégia local). `max_total` < 1 vira 1 (o primário sempre existe).
    `local_only` exige `is_local`; sem ele nada é considerado local."""

    def local_ok(entry: ModelEntry) -> bool:
        return not local_only or bool(is_local and is_local(entry))

    if not local_ok(primary):
        return []  # fail-closed: o resolvedor nunca deveria chegar aqui
    limit = max(1, int(max_total))
    plan: list[Attempt] = [Attempt(primary, None, PRIMARY)]
    tried = {primary.name}

    def add(attempt: Attempt, *, new_model: bool = True) -> None:
        if len(plan) < limit:
            plan.append(attempt)
            if new_model:
                tried.add(attempt.entry.name)

    add(Attempt(primary, None, SAME_MODEL_RETRY), new_model=False)
    if (
        fallback is not None
        and fallback.name not in tried
        and fallback.allow_fallback
        and local_ok(fallback)
    ):
        add(Attempt(fallback, None, FALLBACK))
    for cand in candidates_ranked:
        if len(plan) >= limit:
            break
        if cand.name in tried or not cand.allow_fallback or not local_ok(cand):
            continue
        add(Attempt(cand, escalated_reasoning(reasoning_requested, cand), ESCALATION))
        break  # UMA escalation
    return plan
