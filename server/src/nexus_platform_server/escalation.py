# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""LLM proxy escalation ladder (NAIE 3.2) — pure planner, no I/O.

`plan_attempts` returns the ORDERED sequence of possible attempts; the one that
executes (llm_proxy) walks the list and only advances while the failure is
retriable (`retriable_failure`). The ladder:

  1. primary             — the resolved model;
  2. same_model_retry    — ONE repetition of the primary (transport/5xx/429);
  3. fallback            — the configured/ranked fallback (allow_fallback);
  4. escalation          — best remaining candidate of the `performance` ranking
                           not yet tried, with a reasoning level one above.

Hard rules: never exceeds `max_total` attempts; a model is never tried
twice (except the primary's single retry); with `local_only` every attempt
is local — whatever is not local is discarded, without escalating to cloud
(fail-closed). The eligibility filters (group, routing_enabled, vision,
context) belong to the CALLER: `candidates_ranked` already comes from policies.rank."""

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

# full request scale, from cheapest to most expensive; with no request/auto the
# presumed starting point is "medium" (default of the reasoning models)
_SCALE = ("off", *REASONING_LEVELS)
_DEFAULT_BASE = "medium"


@dataclass(frozen=True)
class Attempt:
    entry: ModelEntry
    reasoning_override: str | None  # only on escalation; None = use the request
    kind: str  # primary | same_model_retry | fallback | escalation


# The account behind the key is out of credit / over a spend cap. Providers report it
# under a 402, or a 400/403/429 whose body says so (Anthropic 400, OpenRouter 403,
# OpenAI/Gemini 429). Waiting does not help, and the SAME provider will refuse again.
QUOTA_MARKERS = (
    "insufficient_quota",
    "credit balance",
    "insufficient credits",
    "spend limit",
    "spending cap",
    "billing_hard_limit",
    "prepayment credits",
    "credits are depleted",
    "key limit exceeded",
    "exceeded your current quota",
)

# failure classes the ladder reacts to
TRANSIENT = "transient"  # transport / 5xx / plain 429: a retry on the same model may work
QUOTA = "quota"  # out of credit: only another PROVIDER can serve
TTFT = "ttft"  # no first token in time: the model is stalled, retrying it is wasted time


def retry_class(status: int | None, body: bytes | str | None = None) -> str | None:
    """Failure class authorizing the NEXT attempt, or None = goes to the client.
    None status = transport error. Quota is checked before the rate limit, as a
    429 may say "credit balance" (Bifrost's FailureClassQuota). Any other 4xx is
    a request error (retrying changes nothing)."""
    if status is None:
        return TRANSIENT
    if status == 402:
        return QUOTA
    if status in (400, 403, 429) and body:
        text = body.decode("utf-8", "ignore") if isinstance(body, bytes) else str(body)
        low = text[:4000].lower()
        if any(marker in low for marker in QUOTA_MARKERS):
            return QUOTA
    if status >= 500 or status == 429:
        return TRANSIENT
    return None


def retriable_failure(status: int | None, body: bytes | str | None = None) -> bool:
    """Does the failure authorize the NEXT attempt? None = transport error."""
    return retry_class(status, body) is not None


def should_skip(att: "Attempt", failure_class: str | None, failed: ModelEntry) -> bool:
    """After a failure of `failure_class` on `failed`, is `att` pointless?
    - quota / ttft: repeating the same model cannot help (same account / stalled);
    - quota: any model of the same provider shares the account, so it fails too."""
    if failure_class is None:
        return False
    if att.kind == SAME_MODEL_RETRY and failure_class in (QUOTA, TTFT):
        return True
    if failure_class == QUOTA and failed.provider_id and att.entry.provider_id == failed.provider_id:
        return True
    return False


def escalated_reasoning(requested: str | None, entry: ModelEntry) -> str | None:
    """One level above the request, capped at the maximum the model declares.
    None = no way to go up (model without reasoning, or already at the ceiling)."""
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
    """Sequence of attempts (see the module docstring). `candidates_ranked`:
    eligible in order of preference (`performance` ranking; `local` in the
    local strategy). `max_total` < 1 becomes 1 (the primary always exists).
    `local_only` requires `is_local`; without it nothing is considered local."""

    def local_ok(entry: ModelEntry) -> bool:
        return not local_only or bool(is_local and is_local(entry))

    if not local_ok(primary):
        return []  # fail-closed: the resolver should never get here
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
