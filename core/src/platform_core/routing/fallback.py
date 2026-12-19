"""Ordered fallback chain + failure-class -> action table.

Inspired by Bifrost's FailureClass-driven retry/rotation: the decision to
leave a model is taken from the classified failure reason, not from ad-hoc
string matching at the call site. Pure functions only (no I/O) so the table
is unit-testable.
"""

from __future__ import annotations

from collections.abc import Iterable

# Transient by definition: retry/cooldown own these, never switch models.
STAY_REASONS = frozenset({"rate_limit", "overloaded", "timeout"})

# The model/credential behind this route cannot serve the request and waiting
# will not help (Bifrost: model_access / model_gone / quota / credential).
# ``model_not_found`` always falls back (legacy behaviour); the others only
# when the operator configured an explicit chain (opt-in).
ALWAYS_FALLBACK_REASONS = frozenset({"model_not_found"})
CHAIN_FALLBACK_REASONS = frozenset({"billing", "auth_permanent"})


def reason_triggers_fallback(reason: str, *, chain_configured: bool) -> bool | None:
    """True/False when the table decides; None when the caller must inspect
    the message (unknown reasons keep the legacy string heuristics)."""
    if reason in STAY_REASONS:
        return False
    if reason in ALWAYS_FALLBACK_REASONS:
        return True
    if chain_configured and reason in CHAIN_FALLBACK_REASONS:
        return True
    return None


def next_in_chain(
    chain: Iterable[str],
    *,
    current: str,
    tried: Iterable[str],
    available: Iterable[str],
) -> str | None:
    """First model of ``chain`` that is available, not the failing one and not
    already tried this turn. Order is the operator's priority."""
    skip = {current, *tried}
    avail = set(available)
    for model in chain:
        if model and model not in skip and model in avail:
            return model
    return None
