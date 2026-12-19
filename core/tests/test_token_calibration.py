# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A calibração do estimador só vale para turnos de UMA chamada LLM: o
``input_tokens`` do evento ``done`` é a soma de todas as chamadas do turno."""

from __future__ import annotations

from platform_core.agent.llm import ChatMessage, Role
from platform_core.agent.loop.agent import Agent
from platform_core.agent.loop.overflow import estimate_tokens, tools_and_system_overhead


def _agent() -> Agent:
    a = object.__new__(Agent)
    a._token_calibration = {}
    return a


def _history() -> list[ChatMessage]:
    return [ChatMessage(role=Role.USER, content="x" * 4000), ChatMessage(role=Role.ASSISTANT, content="y" * 4000)]


def _modelled(h) -> int:
    return estimate_tokens(h) + tools_and_system_overhead()


def test_single_call_turn_calibrates():
    a, h = _agent(), _history()
    a._record_token_calibration("s1", _modelled(h) * 2, h)
    assert a._calibration_for("s1") > 1.0


def test_multi_iteration_turn_is_not_calibrated():
    a, h = _agent(), _history()
    a._record_token_calibration("s1", _modelled(h) * 20, h, iterations=26)
    assert a._calibration_for("s1") == 1.0
