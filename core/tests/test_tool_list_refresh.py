# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A tool loaded by ``tool_search`` is declared on the next request of the same turn.

Live failure (2026-12-22 to 2027-01-01): loom read the tool list once per turn,
so the model was told to call a tool it could not emit and repeated
``tool_search`` until the loop guard stopped the turn.
"""
from __future__ import annotations

import json

from loom.loop import Agent, AgentConfig
from loom.types import (
    ChatMessage,
    ContentDeltaEvent,
    Role,
    StopEvent,
    StopReason,
    ToolCallDeltaEvent,
)
from test_tool_discovery_sticky_cap import reg  # noqa: F401 — shared fixture

from platform_core.agent.llm import ChatMessage as NexusMessage
from platform_core.agent.llm import ToolCall
from platform_core.agent.llm.anthropic import AnthropicProvider
from platform_core.agent.llm.bedrock import BedrockProvider
from platform_core.agent.loop.repeat_guard import STOP_AT, install_repeat_guard


class _Provider:
    """Emits the scripted tool calls in order, then answers in text."""

    def __init__(self, calls: list[tuple[str, dict]]) -> None:
        self.calls = calls
        self.seen: list[set[str]] = []

    async def chat_stream(self, messages, tools=None, model=None, **kw):
        self.seen.append({t.name for t in tools or []})
        n = len(self.seen)
        if n <= len(self.calls):
            name, args = self.calls[n - 1]
            yield ToolCallDeltaEvent(index=0, id=f"c{n}", name=name, arguments_delta=json.dumps(args))
            yield StopEvent(stop_reason=StopReason.TOOL_USE)
        else:
            yield ContentDeltaEvent(delta="done")
            yield StopEvent(stop_reason=StopReason.STOP)


async def _turn(registry, provider: _Provider) -> None:
    agent = Agent(provider=provider, tool_registry=registry, config=AgentConfig(max_iterations=12))
    async for _ in agent.run_turn_stream([ChatMessage(role=Role.USER, content="go")]):
        pass


async def test_discovered_tool_is_declared_in_the_same_turn(reg):  # noqa: F811
    provider = _Provider([("tool_search", {"names": ["dashboard_manage"]}), ("dashboard_manage", {})])
    await _turn(reg, provider)
    assert "dashboard_manage" not in provider.seen[0]
    assert "dashboard_manage" in provider.seen[1]


async def test_repeat_guard_hard_stop_removes_the_tools(reg):  # noqa: F811
    install_repeat_guard(reg)
    provider = _Provider([("context_status", {})] * STOP_AT)
    await _turn(reg, provider)
    assert provider.seen[STOP_AT - 1]
    assert provider.seen[STOP_AT] == set()


def _history() -> list[NexusMessage]:
    return [
        NexusMessage(role=Role.USER, content="go"),
        NexusMessage(role=Role.ASSISTANT, content="", tool_calls=[ToolCall(id="c1", name="vault_read", arguments={})]),
        NexusMessage(role=Role.TOOL, content="ok", tool_call_id="c1"),
    ]


def test_anthropic_declares_used_tools_when_the_list_is_empty():
    p = AnthropicProvider.__new__(AnthropicProvider)
    p._temperature = 0.0
    _, _, kwargs = p._prepare_call("claude-x", _history(), None, [])
    assert [t["name"] for t in kwargs["tools"]] == ["vault_read"]
    assert kwargs["tool_choice"] == {"type": "none"}


def test_bedrock_declares_used_tools_when_the_list_is_empty():
    p = BedrockProvider.__new__(BedrockProvider)
    p._temperature = 0.0
    kwargs = p._prepare_call(_history(), "anthropic.claude-x", None, [])
    assert [t["toolSpec"]["name"] for t in kwargs["toolConfig"]["tools"] if "toolSpec" in t] == ["vault_read"]
