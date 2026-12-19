# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Gateway routing metadata, collected per turn.

The gateway (llm_proxy) answers each call with ``X-Nexus-*`` headers. The
OpenAI-compat provider calls ``record(headers)`` on each response; whoever starts the
turn calls ``begin_turn()`` and, at the end, attaches ``summary()`` to the ``done`` event.
Without ``begin_turn()`` (or without ``X-Nexus-*`` headers) nothing is recorded.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Callable, Mapping

_CALLS: ContextVar[list[dict[str, Any]] | None] = ContextVar("NEXUS_ROUTING_CALLS", default=None)
# Mutable turn state (shared with child tasks): notifier + "already notified".
_STATE: ContextVar[dict[str, Any] | None] = ContextVar("NEXUS_ROUTING_STATE", default=None)


def begin_turn(notify: Callable[[dict[str, Any]], None] | None = None) -> None:
    """Open a new, isolated collector for the current turn.

    ``notify`` (optional) is called ONCE, on the gateway's first response,
    with the turn's classification — before the first token. Failures are ignored.
    """
    _CALLS.set([])
    _STATE.set({"notify": notify, "fired": False})


def _num(raw: str | None, cast: Any) -> Any:
    try:
        return cast(raw) if raw not in (None, "") else None
    except (TypeError, ValueError):
        return None


def record(headers: Mapping[str, str]) -> None:
    """Record the X-Nexus-* headers of a response; ignore anything that isn't one."""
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
    except Exception:  # noqa: BLE001 — telemetry never breaks the call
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
    except Exception:  # noqa: BLE001 — a UI hint never breaks the turn
        pass


def summary() -> dict[str, Any] | None:
    """Turn summary, or None if no call brought gateway headers."""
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
    # Turn classification: only when the gateway reported it (old contract intact).
    for k in ("tier", "domain"):
        if last.get(k):
            out[k] = last[k]
    return out
