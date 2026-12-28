# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Asynchronous bot messages: the chat outbox and the notices sent to the gateway."""

from __future__ import annotations

import json
import time

import pytest

from platform_core.agent.context import CURRENT_SESSION_ID, UNATTENDED
from platform_core.agent.deliver_message_tool import DeliverMessageHandler
from platform_core.agent.llm import ChatMessage, Role
from platform_core.agent.loop.agent import _merge_assistant_runs
from platform_core.server.events import SessionEvent
from platform_core.server.services import background_turn, bot_messages
from platform_core.server.services.bot_messages import BotMessages
from platform_core.server.session_store import SessionStore


@pytest.fixture
def store(tmp_path):
    return SessionStore(db_path=tmp_path / "sessions.sqlite")


class _Sent(list):
    up = True


@pytest.fixture
def sent(monkeypatch):
    out = _Sent()

    async def sender(op, payload):
        if out.up:
            out.append((op, payload))
        return out.up

    monkeypatch.setattr(bot_messages, "_sender", sender)
    monkeypatch.setattr(bot_messages, "_VERIFY_AFTER_S", 0.0)
    return out


@pytest.fixture
def svc(store, monkeypatch):
    s = BotMessages(store)
    chat = store.create()
    store.replace_history(chat.id, [ChatMessage(role=Role.USER, content="oi"),
                                    ChatMessage(role=Role.ASSISTANT, content="olá")])
    s.chat = chat.id
    monkeypatch.setattr(s, "_target", lambda project_id, run_session: chat.id)
    store.notice_hook = s.on_event
    return s


def _texts(store, sid):
    return [m.content for m in store.get(sid).history]


async def test_message_lands_in_the_chat_then_notifies(store, svc, sent):
    assert svc.deliver(title="Relatório", summary="3 contas vencem.", body="| a |", run_session="run1") == {"ok": True}
    await svc.drain()
    last = store.get(svc.chat).history[-1]
    assert "Relatório" in last.content and "| a |" in last.content and "#/chat/run1" in last.content
    assert store.get(svc.chat).message_origins[2] == "notice"
    op, payload = sent[-1]
    assert op == "notice" and payload["kind"] == "bot_message"
    assert payload["ref"]["session_id"] == svc.chat and payload["body"] == "3 contas vencem."
    await svc.drain()
    assert len(sent) == 1 and len(_texts(store, svc.chat)) == 3


async def test_waits_for_the_turn_in_flight(store, svc, sent, monkeypatch):
    busy = {"on": True}
    monkeypatch.setattr(svc, "_busy", lambda sid: busy["on"])
    svc.deliver(title="t", summary="s")
    assert await svc.drain() is True
    assert not sent and len(_texts(store, svc.chat)) == 2
    busy["on"] = False
    await svc.drain()
    assert sent and len(_texts(store, svc.chat)) == 3


async def test_rewritten_when_a_starting_turn_overwrote_it(store, svc, sent, monkeypatch):
    monkeypatch.setattr(bot_messages, "_VERIFY_AFTER_S", 3600.0)
    svc.deliver(title="t", summary="s")
    await svc.drain()
    before = store.get(svc.chat).history[:2]
    store.replace_history(svc.chat, list(before))  # the turn saved its own view
    monkeypatch.setattr(bot_messages, "_VERIFY_AFTER_S", 0.0)
    await svc.drain()
    assert _texts(store, svc.chat)[-1].startswith("**t**")
    assert len(sent) == 1  # the user is told once


async def test_gateway_away_is_retried_in_order_after_a_restart(store, svc, sent):
    sent.up = False
    svc.deliver(title="primeira", summary="s")
    svc.deliver(title="segunda", summary="s")
    assert await svc.drain() is True
    assert len(_texts(store, svc.chat)) == 4 and not sent
    sent.up = True
    store._loom._db.execute("UPDATE notice_outbox SET next_at=0")
    again = BotMessages(store)  # a new process
    await again.drain()
    assert [p["title"] for _, p in sent] == ["primeira", "segunda"]
    assert len(_texts(store, svc.chat)) == 4  # nothing written twice


async def test_limit_and_dedupe_are_per_run(store, svc, sent):
    for _ in range(bot_messages.MAX_PER_RUN):
        assert svc.deliver(title="t", summary="s", run_session="r")["ok"]
    assert not svc.deliver(title="t", summary="s", run_session="r")["ok"]
    assert svc.deliver(title="t", summary="s", run_session="r", since=time.time() + 1)["ok"]


async def test_failure_is_silent_when_the_bot_already_spoke(store, svc, sent):
    svc.deliver(title="t", summary="s", run_session="r")
    svc.deliver_failure(what="card", reason="boom", run_session="r", project_id=None, dedupe_key="f")
    svc.deliver_failure(what="card", reason="boom", run_session="r2", project_id=None, dedupe_key="f")
    svc.deliver_failure(what="card", reason="boom", run_session="r3", project_id=None, dedupe_key="f")
    await svc.drain()
    assert [p["kind"] for _, p in sent] == ["bot_message", "bot_failure"]


async def test_questions_become_notices_and_answers_resolve_them(store, svc, sent):
    store.publish("s1", SessionEvent(kind="user_request", data={
        "request_id": "q1", "kind": "form", "prompt": "Senha?", "fields": [{"name": "password"}],
    }))
    store.publish("s1", SessionEvent(kind="user_request_answered", data={"request_id": "q1"}))
    await svc.drain()
    assert [op for op, _ in sent] == ["notice", "resolve"]
    notice = sent[0][1]
    assert notice["dedupe_key"] == "hitl:q1" and notice["ref"]["form"] == "form"
    assert "password" not in json.dumps(notice)  # form fields never leave the worker
    assert sent[1][1] == {"dedupe_key": "hitl:q1"}


async def test_startup_drops_questions_nobody_can_answer(store, sent):
    store.persist_hitl_pending(
        session_id="s1", request_id="p1", tool_call_id="t", kind="choice", prompt="?",
        choices=["a"], fields=None, form_title=None, form_description=None, default=None,
        timeout_seconds=300,
    )
    s = BotMessages(store)
    s.start()
    await s.stop()
    await s.drain()
    assert sent[0] == ("resolve", {"prefix": "hitl:", "keep": ["hitl:p1"]})


async def test_tool_only_works_unattended(store, svc, sent, monkeypatch):
    monkeypatch.setattr(bot_messages, "_service", svc)
    handler = DeliverMessageHandler(session_store=store)
    args = {"title": "t", "summary": "s"}
    token = CURRENT_SESSION_ID.set(store.create().id)
    try:
        assert json.loads(await handler.invoke(args))["ok"] is False
        unattended = UNATTENDED.set(True)
        try:
            assert json.loads(await handler.invoke(args))["ok"] is True
        finally:
            UNATTENDED.reset(unattended)
    finally:
        CURRENT_SESSION_ID.reset(token)


def test_consecutive_assistant_messages_are_merged_for_the_model():
    history = [ChatMessage(role=Role.ASSISTANT, content="a"), ChatMessage(role=Role.ASSISTANT, content="b"),
               ChatMessage(role=Role.USER, content="c")]
    assert [m.content for m in _merge_assistant_runs(history)] == ["a\n\nb", "c"]
    assert len(history) == 3


def test_a_session_counts_as_running_only_during_the_turn():
    assert not background_turn.is_running("nope") and background_turn.started_at("nope") == 0


def test_tool_is_advertised_only_to_background_runs():
    from platform_core.agent.tool_discovery import _surface_filtered

    assert "deliver_message" not in _surface_filtered({"deliver_message", "vault_read"})
    token = UNATTENDED.set(True)
    try:
        assert "deliver_message" in _surface_filtered({"deliver_message"})
    finally:
        UNATTENDED.reset(token)


@pytest.mark.parametrize("job_type,told", [("workflow", True), ("dashboard_op", False)])
async def test_a_model_error_with_no_reply_is_a_failure(store, svc, sent, monkeypatch, job_type, told):
    class _Agent:
        async def run_turn_stream(self, message, **kw):
            yield {"type": "error", "detail": "model_not_found: nope"}
            yield {"type": "done", "messages": [*kw["history"], ChatMessage(role=Role.USER, content=message)]}

    monkeypatch.setattr(bot_messages, "_service", svc)
    result = await background_turn.run_background_turn(
        session_id="run9", seed_message="go", agent_=_Agent(), store=store,
        history_override=[], job_type=job_type, job_label="workflow abc")
    assert result.status == "done"  # the run's own outcome is left as it was
    await svc.drain()
    assert any(p.get("kind") == "bot_failure" for _, p in sent) is told

