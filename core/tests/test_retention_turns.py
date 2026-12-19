# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Compaction must not leave a question without its answer (partition)."""

from __future__ import annotations

from platform_core.agent.llm import ChatMessage, Role
from platform_core.agent.llm.types import ToolCall
from platform_core.agent.loop.relevance import MessageScore
from platform_core.agent.loop.retention import partition


def _scores(msgs, high=()):
    # users score high (like production: short question clears the threshold);
    # everything else low unless listed in ``high``.
    return [
        MessageScore(index=i, score=0.9 if (m.role == Role.USER or i in high) else 0.0, factors={})
        for i, m in enumerate(msgs)
    ]


def _history():
    return [
        ChatMessage(role=Role.USER, content="faz isso"),  # 0
        ChatMessage(role=Role.ASSISTANT, content="ok", tool_calls=[ToolCall(id="a", name="t", arguments={})]),  # 1
        ChatMessage(role=Role.TOOL, content="r", tool_call_id="a", name="t"),  # 2
        ChatMessage(role=Role.ASSISTANT, content="feito, resumo longo"),  # 3
        ChatMessage(role=Role.USER, content="falta algo?"),  # 4
        ChatMessage(role=Role.ASSISTANT, content="nao"),  # 5
        ChatMessage(role=Role.USER, content="agora"),  # 6
        ChatMessage(role=Role.ASSISTANT, content="certo"),  # 7
    ]


def test_question_goes_to_summary_with_its_answer():
    msgs = _history()
    plan = partition(msgs, _scores(msgs), recent_k=2)
    assert set(plan.summarize) == {0, 1, 2, 3, 4, 5}
    assert not plan.relevant
    assert set(plan.recent) | set(plan.protected) == {6, 7}


def test_question_stays_when_its_answer_stays():
    msgs = _history()
    plan = partition(msgs, _scores(msgs, high={3}), recent_k=2)
    assert {0, 3} <= set(plan.relevant)
    assert set(plan.summarize) == {1, 2, 4, 5}


def test_recent_and_protected_units_are_never_moved():
    msgs = _history()
    plan = partition(msgs, _scores(msgs), recent_k=4)
    assert {4, 5, 6, 7} <= set(plan.recent) | set(plan.protected)
