# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Metadados de roteamento do gateway (headers X-Nexus-*) por turno."""

from __future__ import annotations

import asyncio
import json

import httpx

from platform_core.agent.llm import routing_meta
from platform_core.agent.llm.auth import StaticBearerAuth
from platform_core.agent.llm.openai import OpenAIProvider
from platform_core.agent.llm.types import ChatMessage

_OK = {
    "id": "x", "model": "m",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "oi"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}
_GW = {
    "X-Nexus-Route-Source": "classified",
    "X-Nexus-Attempts": "2",
    "X-Nexus-Cost-Estimate": "0.0025",
    "X-Nexus-Reasoning-Effective": "high",
    "X-Nexus-Model": "auto",
    "X-Nexus-Upstream-Model": "gpt-x",
}


def _provider(handler) -> OpenAIProvider:
    p = OpenAIProvider(base_url="http://gw/v1", auth=StaticBearerAuth("k"), model="m")
    p._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return p


def _msgs() -> list[ChatMessage]:
    return [ChatMessage(role="user", content="oi")]


def _sse() -> bytes:
    chunk = {"choices": [{"index": 0, "delta": {"content": "oi"}, "finish_reason": None}]}
    fin = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
    return (f"data: {json.dumps(chunk)}\n\ndata: {json.dumps(fin)}\n\ndata: [DONE]\n\n").encode()


def test_non_streaming_capture():
    p = _provider(lambda r: httpx.Response(200, json=_OK, headers=_GW))

    async def go():
        routing_meta.begin_turn()
        await p.chat(_msgs())
        return routing_meta.summary()

    assert asyncio.run(go()) == {
        "calls": 1, "model": "auto", "upstream_model": "gpt-x", "source": "classified",
        "attempts": 2, "cost_estimate_usd": 0.0025, "reasoning_effective": "high",
        "escalated": True,
    }


def test_streaming_capture():
    p = _provider(lambda r: httpx.Response(
        200, content=_sse(), headers={**_GW, "content-type": "text/event-stream"}))

    async def go():
        routing_meta.begin_turn()
        async for _ in p.chat_stream(_msgs()):
            pass
        return routing_meta.summary()

    s = asyncio.run(go())
    assert s["calls"] == 1 and s["source"] == "classified" and s["upstream_model"] == "gpt-x"


def test_no_headers_means_none():
    p = _provider(lambda r: httpx.Response(200, json=_OK))

    async def go():
        routing_meta.begin_turn()
        await p.chat(_msgs())
        return routing_meta.summary()

    assert asyncio.run(go()) is None


def test_record_without_begin_turn_is_noop():
    async def go():
        routing_meta.record({"x-nexus-model": "a"})
        return routing_meta.summary()

    assert asyncio.run(go()) is None


def test_summary_math():
    async def go():
        routing_meta.begin_turn()
        routing_meta.record({"x-nexus-attempts": "1", "x-nexus-cost-estimate": "0.01",
                             "x-nexus-reasoning-effective": "low", "x-nexus-model": "a",
                             "x-nexus-route-source": "affinity"})
        routing_meta.record({"x-nexus-attempts": "3", "x-nexus-cost-estimate": "0.02",
                             "x-nexus-reasoning-effective": "high", "x-nexus-model": "b",
                             "x-nexus-route-source": "classified"})
        return routing_meta.summary()

    s = asyncio.run(go())
    assert s["calls"] == 2 and s["attempts"] == 4 and s["escalated"] is True
    assert abs(s["cost_estimate_usd"] - 0.03) < 1e-9
    assert s["reasoning_effective"] == "high" and s["model"] == "b" and s["source"] == "classified"


def test_not_escalated_when_single_attempts():
    async def go():
        routing_meta.begin_turn()
        routing_meta.record({"x-nexus-attempts": "1"})
        routing_meta.record({"x-nexus-attempts": "1"})
        return routing_meta.summary()

    s = asyncio.run(go())
    assert s["escalated"] is False and s["attempts"] == 2


def test_garbage_values_tolerated():
    async def go():
        routing_meta.begin_turn()
        routing_meta.record({"x-nexus-attempts": "abc", "x-nexus-cost-estimate": "n/a",
                             "x-nexus-model": "a"})
        return routing_meta.summary()

    s = asyncio.run(go())
    assert s["attempts"] == 0 and s["cost_estimate_usd"] == 0.0 and s["escalated"] is False


def test_concurrent_turns_isolated():
    async def turn(name: str, n: int):
        routing_meta.begin_turn()
        for _ in range(n):
            routing_meta.record({"x-nexus-model": name, "x-nexus-attempts": "1"})
            await asyncio.sleep(0)
        return routing_meta.summary()

    async def go():
        return await asyncio.gather(turn("a", 2), turn("b", 3))

    a, b = asyncio.run(go())
    assert (a["model"], a["calls"]) == ("a", 2)
    assert (b["model"], b["calls"]) == ("b", 3)


def test_no_leak_into_next_turn():
    async def go():
        routing_meta.begin_turn()
        routing_meta.record({"x-nexus-model": "a"})
        routing_meta.begin_turn()
        return routing_meta.summary()

    assert asyncio.run(go()) is None


def test_chat_reply_routing_optional():
    from platform_core.server.schemas import ChatReply

    base = dict(session_id="s", reply="", trace=[], skills_touched=[], iterations=0)
    assert ChatReply(**base).model_dump()["routing"] is None
    assert ChatReply(**base, routing={"calls": 1}).routing == {"calls": 1}


# ── `done` do ChatTurnRunner ─────────────────────────────────────────────

async def _run_runner(record_headers: dict | None):
    from types import SimpleNamespace

    from platform_core.server.services.chat_turn_runner import ChatTurnRunner

    async def stream(*_a, **_k):
        if record_headers is not None:
            routing_meta.record(record_headers)
        yield {"type": "done", "reply": "ok", "messages": [], "usage": {"model": "m"}}

    class Store:
        _trace_suppressed: set = set()

        def __getattr__(self, _name):
            return lambda *a, **k: None

    runner = ChatTurnRunner(
        agent=SimpleNamespace(run_turn_stream=stream),
        store=Store(), session_id="s_rm", message="oi", context="", model_id="m",
        pre_turn_history=[], attachment_parts=None, resume_working_messages=None,
        tracker=SimpleNamespace(done=lambda *a, **k: None),
        turn_job_id="job", publish_job_event=None,
    )
    seen: list[dict] = []
    runner._publish = lambda ev: seen.append(ev)  # type: ignore[method-assign]
    await runner.start()
    return [e for e in seen if isinstance(e, dict) and e.get("type") == "done"]


async def test_done_carries_routing_when_present():
    done = await _run_runner({"x-nexus-model": "auto", "x-nexus-attempts": "2"})
    assert len(done) == 1
    assert done[0]["routing"]["attempts"] == 2 and done[0]["routing"]["escalated"] is True


async def test_done_has_no_routing_key_without_headers():
    done = await _run_runner(None)
    assert len(done) == 1 and "routing" not in done[0]


def test_sse_done_frame_carries_routing():
    """The SSE accumulator rebuilds `done` with fixed keys — `routing` has
    to pass through it (found in the live test: the event had it, the frame did not)."""
    import json

    from platform_core.server.routes._streaming import TurnAccumulator

    routing = {"calls": 1, "model": "GLM", "source": "classified", "attempts": 1,
               "cost_estimate_usd": 0.0, "reasoning_effective": "unsupported", "escalated": False}
    event = {"type": "done", "session_id": "s", "reply": "ok", "usage": {"model": "m"},
             "routing": routing}
    frames = TurnAccumulator().process_event(event)
    payload = json.loads(frames[-1].split("data:", 1)[1].strip())
    assert payload["routing"] == routing

    event.pop("routing")
    frames = TurnAccumulator().process_event(event)
    assert "routing" not in json.loads(frames[-1].split("data:", 1)[1].strip())


# ── classification hint right in the 1st reply (routing_hint) ──────────────────


def test_notify_fires_once_with_tier_and_domain():
    seen: list[dict] = []
    routing_meta.begin_turn(notify=seen.append)
    h = httpx.Headers({"X-Nexus-Tier": "complex", "X-Nexus-Domain": "coding",
                       "X-Nexus-Route-Source": "classified", "X-Nexus-Reasoning-Effective": "high"})
    routing_meta.record(h)
    routing_meta.record(h)  # 2nd call of the same turn: does not repeat
    assert seen == [{"tier": "complex", "domain": "coding",
                     "source": "classified", "reasoning": "high"}]
    s = routing_meta.summary()
    assert s["tier"] == "complex" and s["domain"] == "coding"


def test_notify_ignores_responses_without_classification_and_swallows_errors():
    seen: list[dict] = []
    routing_meta.begin_turn(notify=seen.append)
    routing_meta.record(httpx.Headers({"X-Nexus-Model": "auto"}))  # sem tier/domain
    assert seen == []

    def boom(_h):
        raise RuntimeError("ui")

    routing_meta.begin_turn(notify=boom)
    routing_meta.record(httpx.Headers({"X-Nexus-Tier": "simple", "X-Nexus-Domain": "general"}))  # does not propagate
    assert routing_meta.summary()["tier"] == "simple"
