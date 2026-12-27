"""Two calls of one conversation must share their leading bytes on every provider path.

The clock moves between the calls: if it (or anything else that changes per call) comes before the
conversation, the provider's prompt cache is lost.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import loom.types as lt
import pytest

from platform_core import turn_note
from platform_core.agent._loom_bridge.adapter import with_turn_note
from platform_core.agent._loom_bridge.message import _loom_to_nexus_message
from platform_core.agent.context import CONTEXT_PRESSURE
from platform_core.agent.llm import anthropic as anthropic_mod
from platform_core.agent.llm import bedrock as bedrock_mod
from platform_core.agent.llm.auth import StaticBearerAuth
from platform_core.agent.llm.mlx_provider import MlxProvider
from platform_core.agent.llm.openai import OpenAIProvider
from platform_core.agent.llm.prompt_cache import mark_conversation
from platform_core.agent.loop import _builder
from test_builder_before_llm_call_characterization import hook  # noqa: F401  (fixture)

USER = lt.ChatMessage(role=lt.Role.USER, content="list my notes")
ROUND = [
    lt.ChatMessage(
        role=lt.Role.ASSISTANT,
        tool_calls=[lt.ToolCall(id="c1", name="vault_list", arguments='{"path":"a"}')],
    ),
    lt.ChatMessage(role=lt.Role.TOOL, tool_call_id="c1", name="vault_list", content="x.md"),
]


@pytest.fixture()
def calls(hook, monkeypatch):  # noqa: F811
    """Messages of three consecutive calls of a turn, a minute and more pressure apart."""
    out = []
    history: list[Any] = [USER]
    for n in range(3):
        monkeypatch.setattr(_builder, "_time_location_block", lambda n=n: f"UTC 10:0{n}")
        token = CONTEXT_PRESSURE.set(f"\n\npressure {n}")
        try:
            built = hook.cfg.before_llm_call(list(history))
            assert all("<nexus-context>" not in str(m.content) for m in built)  # what is stored
            built = with_turn_note(built)
        finally:
            CONTEXT_PRESSURE.reset(token)
        out.append([_loom_to_nexus_message(m) for m in built])
        history += ROUND
    return out


def _assert_prefix(first: Any, second: Any) -> None:
    """Everything of ``first`` up to its note opens ``second``."""
    a, b = (json.dumps(x, ensure_ascii=False, sort_keys=True) for x in (first, second))
    head = a[: a.rindex("<nexus-context>")].removesuffix("\\n\\n")
    assert "list my notes" in head
    assert b.startswith(head)


def test_openai_compatible_zai_included(calls) -> None:
    provider = OpenAIProvider(base_url="http://x/v1", auth=StaticBearerAuth("k"), model="glm-5.3")
    sent = [provider._build_payload("glm-5.3", c, None, None)["messages"] for c in calls]
    for first, second in zip(sent, sent[1:], strict=False):
        _assert_prefix(first, second)
        assert [m["role"] for m in first].count("system") == 1
    # The note is the very end and never stays behind in an older message.
    assert sent[2][-1]["role"] == "tool" and "UTC 10:02" in sent[2][-1]["content"]
    assert json.dumps(sent[2]).count("<nexus-context>") == 1


def test_local_mlx(calls) -> None:
    sent = [MlxProvider._strip_markers(c) for c in calls]
    _assert_prefix(sent[0], sent[1])
    _assert_prefix(sent[1], sent[2])


def _before_breakpoint(messages: list[dict[str, Any]], marker: str) -> list[Any]:
    """Flattened blocks up to the conversation breakpoint, without the marker itself."""
    flat: list[Any] = []
    for message in copy.deepcopy(messages):
        content = message["content"]
        for block in [{"type": "text", "text": content}] if isinstance(content, str) else content:
            if marker == "cachePoint" and marker in block:
                return flat
            hit = block.pop(marker, None)
            flat.append((message["role"], block))
            if hit:
                return flat
    raise AssertionError("no breakpoint in the conversation")


@pytest.mark.parametrize("base_url", ["", "https://api.z.ai/api/anthropic"])
def test_anthropic_and_compatible_endpoints(calls, base_url: str) -> None:
    provider = anthropic_mod.AnthropicProvider(api_key="k", base_url=base_url, model="m")
    prepared = [provider._prepare_call("m", c, None, None)[2] for c in calls]
    cached = [_before_breakpoint(k["messages"], "cache_control") for k in prepared]
    for i in (0, 1):
        assert prepared[i]["system"] == prepared[i + 1]["system"]
        assert cached[i + 1][: len(cached[i])] == cached[i]
        assert "nexus-context" not in str(cached[i])
    assert "UTC 10:01" in prepared[1]["messages"][-1]["content"][-1]["text"]
    assert json.dumps(prepared[1]).count("cache_control") <= 4


def test_bedrock(calls) -> None:
    provider = object.__new__(bedrock_mod.BedrockProvider)
    provider._temperature = 0.0
    model = "anthropic.claude-sonnet"
    prepared = [provider._prepare_call(c, model, None, None) for c in calls]
    cached = [_before_breakpoint(k["messages"], "cachePoint") for k in prepared]
    for i in (0, 1):
        assert cached[i + 1][: len(cached[i])] == cached[i]
        assert "nexus-context" not in str(cached[i])
    assert "UTC 10:01" in prepared[1]["messages"][-1]["content"][-1]["text"]
    # A family without prompt caching gets the note inline and no breakpoint.
    plain = provider._prepare_call(calls[0], "meta.llama", None, None)
    assert "cachePoint" not in str(plain) and "UTC 10:00" in str(plain["messages"])


def test_note_round_trip_and_fallbacks() -> None:
    (msg,), ok = turn_note.attach([USER], "now")
    body, note = turn_note.split(msg.content)
    assert ok and body == USER.content and "now" in note
    assert USER.content == "list my notes"  # the stored message is untouched
    assert turn_note.attach([USER], "  ") == ([USER], True)
    assert turn_note.attach([], "now") == ([], False)
    # Text that merely quotes the tag is content, not our note.
    quoted = "a\n\n<nexus-context>\nx\n</nexus-context> b"
    assert turn_note.split(quoted) == (quoted, "")


def test_note_on_a_message_with_an_image() -> None:
    parts = [lt.TextPart(text="look"), lt.ImagePart(source="vault://a.png", media_type="image/png")]
    (msg,), _ = turn_note.attach([lt.ChatMessage(role=lt.Role.USER, content=parts)], "now")
    assert msg.content[:2] == parts and "now" in msg.content[2].text
    encoded = [{"role": "user", "content": [
        {"type": "text", "text": "look"}, {"type": "image", "source": {}},
        {"type": "text", "text": msg.content[2].text}]}]
    blocks = mark_conversation(encoded)[0]["content"]
    assert blocks[1]["cache_control"] and "cache_control" not in blocks[2]


def test_no_message_to_carry_the_note_keeps_it_in_the_prompt(hook, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(_builder, "_time_location_block", lambda: "UTC 10:00")
    out = with_turn_note(hook.cfg.before_llm_call([]))
    assert out[0].content == "PROMPT\n\nUTC 10:00"
    assert mark_conversation([]) == []
