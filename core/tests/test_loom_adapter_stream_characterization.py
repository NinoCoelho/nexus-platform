"""Characterization of ``LoomProviderAdapter.chat_stream`` event translation."""

from __future__ import annotations

import asyncio

import pytest

from platform_core.agent._loom_bridge.adapter import LoomProviderAdapter
from platform_core.agent.llm.types import LLMTransportError


class _FakeProvider:
    _model = "fake-model"

    def __init__(self, events, *, raise_after=None, hang_after=None):
        self.events = events
        self.raise_after = raise_after
        self.hang_after = hang_after
        self.calls = []

    async def chat_stream(self, messages, *, tools=None, model=None, max_tokens=None):
        self.calls.append((model, max_tokens))
        for i, ev in enumerate(self.events):
            if self.hang_after is not None and i == self.hang_after:
                await asyncio.sleep(60)
            yield ev
        if self.raise_after is not None:
            raise self.raise_after

    async def aclose(self):
        pass


def _norm(events):
    return [(type(e).__name__, e.model_dump(exclude_none=False)) for e in events]


async def _run(adapter, **kw):
    out = []
    async for ev in adapter.chat_stream([], **kw):
        out.append(ev)
    return out


async def test_text_usage_and_stop():
    p = _FakeProvider(
        [
            {"type": "delta", "text": "Hel"},
            {"type": "delta", "text": "lo"},
            {
                "type": "finish",
                "finish_reason": "stop",
                "usage": {"input_tokens": 5, "output_tokens": 2, "cache_read_tokens": 1},
            },
        ]
    )
    a = LoomProviderAdapter(p, default_model="m", max_tokens_for=lambda m: 123)
    got = _norm(await _run(a))
    names = [n for n, _ in got]
    assert names == ["ContentDeltaEvent", "ContentDeltaEvent", "UsageEvent", "StopEvent"]
    assert got[0][1]["delta"] == "Hel"
    assert got[2][1]["usage"]["input_tokens"] == 5
    assert got[2][1]["usage"]["cache_read_tokens"] == 1
    assert got[3][1]["stop_reason"] == "stop"
    assert p.calls == [("m", 123)]


async def test_tool_call_streamed_and_validated_on_finish():
    p = _FakeProvider(
        [
            {"type": "tool_call_start", "id": "c1", "name": "vault_read"},
            {"type": "tool_call_delta", "id": "c1", "args_delta": '{"path":'},
            {"type": "tool_call_delta", "id": "c1", "args_delta": '"a.md"}'},
            {"type": "tool_call_end", "id": "c1"},
            {
                "type": "finish",
                "finish_reason": "tool_calls",
                "tool_calls": [{"id": "c1", "name": "vault_read", "arguments": {"path": "a.md"}}],
            },
        ]
    )
    got = _norm(await _run(LoomProviderAdapter(p)))
    assert [n for n, _ in got] == [
        "ToolCallDeltaEvent",
        "ToolCallDeltaEvent",
        "UsageEvent",
        "StopEvent",
    ]
    assert got[0][1]["name"] == "vault_read" and got[0][1]["arguments_delta"] is None
    assert got[1][1]["arguments_delta"] == '{"path": "a.md"}'
    assert got[2][1]["usage"]["input_tokens"] == 0


async def test_tool_call_only_in_finish_and_streamed_only_bad_args():
    p = _FakeProvider(
        [
            {"type": "tool_call_start", "id": "s1", "name": "x"},
            {"type": "tool_call_delta", "id": "s1", "args_delta": "{broken"},
            {"type": "tool_call_start", "id": "s2", "name": "y"},
            {"type": "tool_call_delta", "id": "s2", "args_delta": '{"k": 1}'},
            {
                "type": "finish",
                "finish_reason": "weird",
                "tool_calls": [{"id": "f1", "name": "z", "arguments": '{"a":2}'}],
            },
        ]
    )
    got = _norm(await _run(LoomProviderAdapter(p)))
    flat = [(n, d.get("index"), d.get("id"), d.get("name"), d.get("arguments_delta")) for n, d in got]
    assert flat[:6] == [
        ("ToolCallDeltaEvent", 0, "s1", "x", None),
        ("ToolCallDeltaEvent", 1, "s2", "y", None),
        ("ToolCallDeltaEvent", 2, "f1", "z", None),
        ("ToolCallDeltaEvent", 2, "f1", None, '{"a":2}'),
        ("ToolCallDeltaEvent", 0, "s1", None, "{}"),
        ("ToolCallDeltaEvent", 1, "s2", None, '{"k": 1}'),
    ]
    assert got[-1][1]["stop_reason"] == "unknown"


async def test_thinking_sink_and_reasoning_capture():
    seen = []
    p = _FakeProvider(
        [
            {"type": "thinking_delta", "text": "a"},
            {"type": "thinking_delta", "text": "b"},
            {"type": "delta", "text": "x"},
            {"type": "finish", "finish_reason": "stop"},
            {"type": "thinking_delta", "text": "c"},
            {"type": "finish", "finish_reason": "stop", "reasoning_content": "provider-rc"},
        ]
    )
    a = LoomProviderAdapter(p)
    a._thinking_sink = seen.append
    got = await _run(a)
    assert seen == ["a", "b", "c"]
    assert a._reasoning_content_list == ["ab", "provider-rc"]
    assert a._last_reasoning_content == "provider-rc"
    assert sum(type(e).__name__ == "StopEvent" for e in got) == 2


async def test_provider_error_propagates_after_partial_events():
    p = _FakeProvider(
        [{"type": "delta", "text": "x"}], raise_after=LLMTransportError("boom")
    )
    out = []
    with pytest.raises(LLMTransportError, match="boom"):
        async for ev in LoomProviderAdapter(p).chat_stream([]):
            out.append(ev)
    assert [type(e).__name__ for e in out] == ["ContentDeltaEvent"]


async def test_idle_watchdog_after_first_event():
    p = _FakeProvider([{"type": "delta", "text": "x"}, {"type": "delta", "text": "y"}], hang_after=1)
    a = LoomProviderAdapter(p, stream_idle_timeout=0.05)
    out = []
    with pytest.raises(LLMTransportError, match="stream idle"):
        async for ev in a.chat_stream([]):
            out.append(ev)
    assert len(out) == 1


async def test_empty_stream_yields_nothing():
    assert await _run(LoomProviderAdapter(_FakeProvider([]))) == []
