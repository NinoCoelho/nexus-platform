# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Truncation (stop_reason=length) that cuts a tool call: split-and-retry."""
from types import SimpleNamespace

from platform_core.agent.loop import agent as ag
from platform_core.agent.loop.agent import Agent
from platform_core.config_schema import AgentConfig


def _fake(budget: int):
    restarts: list[int] = []
    st = SimpleNamespace(
        split_retry_used=0,
        tr=SimpleNamespace(working_messages=[], pending_tcs={0: {"name": "skill_manage"}}),
    )
    self = SimpleNamespace(
        _nexus_cfg=SimpleNamespace(agent=SimpleNamespace(length_retry_max=budget)),
        _restart_loom_stream=lambda s: restarts.append(1),
    )
    self._split_retry_budget = lambda: Agent._split_retry_budget(self)
    return self, st, restarts


def test_split_retry_runs_once_then_gives_up():
    self, st, restarts = _fake(1)
    assert Agent._maybe_split_retry(self, st) is True
    assert st.split_retry_used == 1 and len(restarts) == 1
    assert st.tr.working_messages[-1].content == ag._SPLIT_RETRY_INSTRUCTION
    assert Agent._maybe_split_retry(self, st) is False


def test_split_retry_disabled():
    self, st, restarts = _fake(0)
    assert Agent._maybe_split_retry(self, st) is False
    assert not restarts


def test_marker_is_stitched_out_of_history():
    lt = ag.lt
    msgs = [
        lt.ChatMessage(role=lt.Role.USER, content="salve em skill"),
        lt.ChatMessage(role=lt.Role.USER, content=ag._SPLIT_RETRY_INSTRUCTION),
        lt.ChatMessage(role=lt.Role.ASSISTANT, content="feito"),
    ]
    ag._stitch_continuations(msgs)
    assert [m.content for m in msgs] == ["salve em skill", "feito"]


def test_config_default():
    assert AgentConfig().length_retry_max == 1
