# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Reasoning resolver (NAIE phase 1): requested level × declared capability
of the model → parameters sent to the upstream.

Regras:
- a model without declared reasoning_levels NEVER receives a reasoning parameter;
- the requested level is clamped to the nearest one the model declares;
- what the client already set explicitly in the body wins (client_explicit);
- a local provider uses chat_template_kwargs.enable_thinking (llama.cpp/vLLM),
  cloud uses reasoning_effort (OpenAI-compat; 'max' goes as 'high' on the wire)."""

from __future__ import annotations

from typing import Any, NamedTuple

from .model_caps import REASONING_LEVELS

REQUEST_LEVELS = ("auto", "off", *REASONING_LEVELS)
_CLIENT_KEYS = ("reasoning_effort", "chat_template_kwargs")


class Resolution(NamedTuple):
    requested: str | None
    effective: str  # unsupported | auto | off | low | medium | high | max
    payload_patch: dict[str, Any]
    reason: str


def parse_reasoning(value: Any) -> str | None:
    """Normalizes the requested level; invalid/absent → None."""
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    return v if v in REQUEST_LEVELS else None


def _clamp(requested: str, declared: list[str]) -> str:
    """Nearest declared level; a tie favors the lower one (less cost)."""
    idx = REASONING_LEVELS.index(requested)
    return min(declared, key=lambda lv: (abs(REASONING_LEVELS.index(lv) - idx),
                                         REASONING_LEVELS.index(lv)))


def resolve_reasoning(
    requested: str | None,
    entry: Any,
    *,
    local: bool,
    body: dict[str, Any] | None = None,
) -> Resolution:
    declared = [lv for lv in REASONING_LEVELS if lv in (entry.reasoning_levels or ())]
    if not declared:
        return Resolution(requested, "unsupported", {}, "model_without_reasoning")
    if requested is None or requested == "auto":
        return Resolution(requested, "auto", {}, "model_default")

    if requested == "off":
        effective, reason = "off", "off"
        patch: dict[str, Any] = (
            {"chat_template_kwargs": {"enable_thinking": False}} if local else {}
        )
    else:
        effective = _clamp(requested, declared)
        reason = "exact" if effective == requested else f"clamped_from_{requested}"
        if local:
            patch = {"chat_template_kwargs": {"enable_thinking": True}}
        else:
            patch = {"reasoning_effort": "high" if effective == "max" else effective}

    # explicit client wins: does not overwrite what it already sent
    if body is not None and any(k in body for k in patch):
        patch = {k: v for k, v in patch.items() if k not in body}
        reason = "client_explicit"
    return Resolution(requested, effective, patch, reason)
