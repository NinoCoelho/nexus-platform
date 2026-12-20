# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Characterization of ``ChatTurnRunner``: event order, queue chaining,
mid-turn injection draining, and LLM error classification.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from platform_core.agent.llm import LLMTransportError
from platform_core.server.services import chat_turn_runner as ctr
from platform_core.server.services.chat_turn_runner import ChatTurnRunner


class Store:
    def __init__(self):
        self._trace_suppressed: set[str] = set()
        self.events: list[dict] = []
        self.usage: list[dict] = []
        self.errors: list[tuple] = []
        self.replaced: list = []
        self._db_path = ":memory:"

    def publish(self, sid, ev):
        self.events.append(dict(ev.data, _kind=ev.kind))

    def replace_history(self, sid, h, **kw):
        self.replaced.append(list(h))

    def get(self, sid):
        return SimpleNamespace(history=[], context="", project_id=None)

    def get_team(self, sid):
        return None

    def bump_usage(self, sid, **kw):
        self.usage.append(kw)

    def log_error(self, sid, reason, **kw):
        self.errors.append((reason, kw))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch, tmp_path):
    monkeypatch.setattr("platform_core.home.routing_costs_db", lambda: tmp_path / "costs.db")
    persisted: list[dict] = []
    monkeypatch.setattr(
        "platform_core.server.routes.chat_stream_helpers.persist_stream_turn",
        lambda **kw: persisted.append(kw),
    )

    async def no_ctx(*a, **k):
        return None

    monkeypatch.setattr("platform_core.server.services.context_usage.build_context_event", no_ctx)
    ctr._persisted = persisted  # type: ignore[attr-defined]


def _runner(stream, store=None, **kw) -> ChatTurnRunner:
    store = store or Store()
    return ChatTurnRunner(
        agent=SimpleNamespace(run_turn_stream=stream),  # type: ignore[arg-type]
        store=store,  # type: ignore[arg-type]
        session_id="s1",
        message="hi",
        context="",
        model_id="m",
        pre_turn_history=[],
        attachment_parts=None,
        resume_working_messages=None,
        tracker=SimpleNamespace(done=lambda *a, **k: None),  # type: ignore[arg-type]
        turn_job_id="job",
        publish_job_event=None,
        **kw,
    )


def _types(store: Store) -> list[str]:
    return [e["type"] if "type" in e else e["_kind"] for e in store.events]


async def test_normal_turn_event_order_and_usage():
    async def stream(message, **kw):
        yield {"type": "delta", "text": "hello"}
        yield {"type": "done", "reply": "hello", "messages": None,
               "usage": {"model": "mm", "input_tokens": 3, "output_tokens": 2, "tool_calls": 1}}

    r = _runner(stream)
    await r.start()
    assert _types(r.store) == ["turn_started", "delta", "done", "turn_settled"]
    done = r.store.events[2]
    assert done["model"] == "mm"
    assert r.store.usage == [
        {"model": "mm", "input_tokens": 3, "output_tokens": 2, "tool_calls": 1}
    ]
    assert r.acc.accumulated_text == "hello"
    assert ctr.get_running_turn("s1") is None
    assert r.store._trace_suppressed == set()
    assert len(ctr._persisted) >= 1


async def test_queued_message_chains_a_follow_up_turn():
    seen: list[str] = []

    async def stream(message, **kw):
        seen.append(message)
        if len(seen) == 1:
            r.enqueue("second", origin="telegram")  # arrives mid-turn, never injected
        yield {"type": "delta", "text": message}
        yield {"type": "done", "reply": message, "messages": None, "usage": {}}

    r = _runner(stream)
    await r.start()
    assert seen == ["hi", "second"]
    t = _types(r.store)
    assert t == [
        "turn_started", "delta", "done", "user_injected", "delta", "done", "turn_settled",
    ]
    inj = next(e for e in r.store.events if e["_kind"] == "user_injected")
    assert inj["text"] == "second" and inj["origin"] == "telegram"
    assert r.origin == "telegram" and r.queue == []
    assert r._finalized is True
    assert r.enqueue("late") is None  # finalized runners refuse


async def test_drain_pending_leaves_chain_only_items():
    async def stream(message, **kw):
        yield {"type": "done", "reply": "", "messages": None, "usage": {}}

    r = _runner(stream)
    a = r.enqueue("inject", origin="web")
    b = r.enqueue("pass", origin="team", chain_only=True)
    out = r.drain_pending()
    assert out == [{"qid": a, "text": "inject", "origin": "web"}]
    assert [q.qid for q in r.queue] == [b]
    assert r.remove_queued(b) is True and r.remove_queued(b) is False


async def test_cancel_drops_queue_and_emits_cancelled_error():
    import asyncio

    async def stream(message, **kw):
        r.enqueue("x")
        raise asyncio.CancelledError()
        yield {}  # pragma: no cover

    r = _runner(stream)
    await r.start()
    t = _types(r.store)
    assert t == ["turn_started", "queue_removed", "error", "done", "turn_settled"]
    err = r.store.events[2]
    assert err["detail"] == "cancelled by user" and err["reason"] == "cancelled"
    assert r.store.events[1]["reason"] == "cancelled"
    assert r.acc.partial_status == "cancelled"


async def test_crash_publishes_terminal_error():
    async def stream(message, **kw):
        raise ValueError("boom")
        yield {}  # pragma: no cover

    r = _runner(stream)
    await r.start()
    err = next(e for e in r.store.events if e["_kind"] == "error")
    assert err["detail"] == "ValueError: boom"
    assert r.acc.partial_status == "crashed"
    assert _types(r.store)[-1] == "turn_settled"


async def test_error_event_sets_partial_status_except_interrupts():
    async def stream(message, **kw):
        yield {"type": "error", "reason": "interrupted"}
        yield {"type": "error", "reason": "context_overflow"}
        yield {"type": "done", "reply": "", "messages": None, "usage": {}}

    r = _runner(stream)
    await r.start()
    assert r.acc.partial_status == "context_overflow"


async def test_compacted_event_strips_tokens_after():
    async def stream(message, **kw):
        yield {"type": "compacted", "tokens_after": 5, "tokens_before": 9}
        yield {"type": "done", "reply": "", "messages": None, "usage": {}}

    r = _runner(stream)
    await r.start()
    ev = next(e for e in r.store.events if e["_kind"] == "compacted")
    assert "tokens_after" not in ev and ev["tokens_before"] == 9


async def test_llm_transport_error_is_classified_and_logged():
    async def stream(message, **kw):
        raise LLMTransportError("upstream 503", status_code=503)
        yield {}  # pragma: no cover

    r = _runner(stream)
    await r.start()
    t = _types(r.store)
    assert t[:3] == ["turn_started", "error", "done"]
    err = r.store.events[1]
    assert err["status_code"] == 503 and err["reason"] is not None
    assert "upstream 503" in err["detail"]
    assert r.acc.partial_status in ("llm_error", "upstream_timeout")
    assert r.store.errors and r.store.errors[0][1]["status_code"] == 503


async def test_budget_exceeded_error_not_retryable(monkeypatch):
    import platform_core.error_classifier as ec

    monkeypatch.setattr(ec, "is_budget_exceeded", lambda e: True)
    monkeypatch.setattr(ec, "budget_exceeded_detail", lambda e: "over budget")

    async def stream(message, **kw):
        raise LLMTransportError("402", status_code=402)
        yield {}  # pragma: no cover

    r = _runner(stream)
    await r.start()
    err = next(e for e in r.store.events if e["_kind"] == "error")
    assert err["reason"] == "budget_exceeded" and err["retryable"] is False
    assert err["detail"] == "over budget"
    assert r.acc.partial_status == "budget_exceeded"
