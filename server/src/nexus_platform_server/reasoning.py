# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Resolvedor de raciocínio (NAIE fase 1): nível pedido × capacidade declarada
do modelo → parâmetros enviados ao upstream.

Regras:
- modelo sem reasoning_levels declarados NUNCA recebe parâmetro de raciocínio;
- nível pedido é ajustado (clamp) ao mais próximo que o modelo declara;
- o que o cliente já setou explicitamente no corpo vence (client_explicit);
- provedor local usa chat_template_kwargs.enable_thinking (llama.cpp/vLLM),
  cloud usa reasoning_effort (OpenAI-compat; 'max' vai como 'high' no fio)."""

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
    """Normaliza o nível pedido; inválido/ausente → None."""
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    return v if v in REQUEST_LEVELS else None


def _clamp(requested: str, declared: list[str]) -> str:
    """Nível declarado mais próximo; empate favorece o menor (menos custo)."""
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

    # cliente explícito vence: não sobrescreve o que ele já mandou
    if body is not None and any(k in body for k in patch):
        patch = {k: v for k, v in patch.items() if k not in body}
        reason = "client_explicit"
    return Resolution(requested, effective, patch, reason)
