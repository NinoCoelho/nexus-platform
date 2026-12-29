# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Characterization tests for ``POST /chat/stream`` (routes/chat_stream.py).

Pin the externally visible behavior (status codes, SSE framing, event order,
queued ack, early-exit paths) so the route can be restructured safely.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from datetime import UTC, datetime

import httpx
import pytest
import pytest_asyncio

import platform_core.home as home
from platform_core.agent.llm import ChatMessage, ChatResponse, LLMProvider, Role, StopReason
from platform_core.agent.loop import Agent
from platform_core.server.app import create_app
from platform_core.server.services import chat_turn_runner as ctr
from platform_core.server.session_store import SessionStore
from platform_core.server.settings import SettingsStore
from platform_core.skills.registry import SkillRegistry


class _Scripted(LLMProvider):
    def __init__(self, text: str = "hello there", boom: bool = False) -> None:
        self.text = text
        self.boom = boom
        self.sent: list = []  # messages of the last streamed call

    async def chat(self, messages, *, tools=None, model=None, max_tokens=None) -> ChatResponse:
        if self.boom:
            raise RuntimeError("provider exploded")
        return ChatResponse(content=self.text, stop_reason=StopReason.STOP)

    async def chat_stream(self, messages, *, tools=None, model=None, max_tokens=None) -> AsyncIterator[dict]:
        self.sent = list(messages)
        if self.boom:
            raise RuntimeError("provider exploded")
        yield {"type": "delta", "text": self.text}
        yield {"type": "finish", "finish_reason": "stop", "content": self.text, "tool_calls": []}


@pytest_asyncio.fixture
async def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict]:
    monkeypatch.setattr(home, "nexus_home", lambda: tmp_path, raising=False)
    monkeypatch.setenv("NEXUS_SKIP_LOCAL_LLM_RESTART", "1")
    monkeypatch.setenv("NEXUS_DISABLE_VAULT_WATCH", "1")
    sessions = SessionStore(db_path=tmp_path / "sessions.sqlite")
    settings = SettingsStore(path=tmp_path / "settings.json")
    registry = SkillRegistry(tmp_path / "skills")

    def _build(provider: LLMProvider) -> httpx.AsyncClient:
        agent = Agent(provider=provider, registry=registry)
        app = create_app(agent=agent, registry=registry, sessions=sessions, settings_store=settings)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    yield {"sessions": sessions, "build": _build}


def _frames(body: str) -> list[tuple[str, dict]]:
    """Parse the body into (event_name, payload). Bare-JSON lines get their ``type``."""
    out: list[tuple[str, dict]] = []
    for block in body.split("\n\n"):
        block = block.strip()
        if not block or block.startswith(":"):
            continue
        name = ""
        data = ""
        for line in block.split("\n"):
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
        if data:
            payload = json.loads(data)
            out.append((name or payload.get("type", ""), payload))
    return out


class _FakeRunner:
    def __init__(self, qid: str | None = "q1") -> None:
        self.qid = qid
        self.enqueued: list[tuple[str, dict]] = []
        self.task = SimpleNamespace(done=lambda: False)

    def enqueue(self, text: str, **kw: Any) -> str | None:
        self.enqueued.append((text, kw))
        return self.qid


async def test_simple_turn_event_order_and_new_session(env) -> None:
    provider = _Scripted()
    async with env["build"](provider) as ac:
        res = await ac.post("/chat/stream", json={"message": "oi"})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")
    assert res.headers["cache-control"] == "no-cache"
    assert res.headers["x-accel-buffering"] == "no"
    names = [n for n, _ in _frames(res.text)]
    assert "delta" in names and "done" in names
    assert names.index("delta") < names.index("done")
    done = dict(_frames(res.text))["done"]
    sid = done["session_id"]
    hist = env["sessions"].get(sid).history
    assert [m.role for m in hist][:2] == [Role.USER, Role.ASSISTANT]
    assert hist[0].content == "oi"
    # The provider got the clock at the end of the conversation; the history did not keep it.
    assert provider.sent[-1].content.startswith("oi\n\n<nexus-context>")
    assert "Current time" not in provider.sent[0].content
    assert hist[1].content == "hello there"


async def test_existing_session_is_reused(env) -> None:
    s = env["sessions"].create()
    env["sessions"].replace_history(s.id, [
        ChatMessage(role=Role.USER, content="antes"), ChatMessage(role=Role.ASSISTANT, content="ok")])
    async with env["build"](_Scripted("segunda")) as ac:
        res = await ac.post("/chat/stream", json={"message": "depois", "session_id": s.id})
    assert dict(_frames(res.text))["done"]["session_id"] == s.id
    texts = [m.content for m in env["sessions"].get(s.id).history]
    assert texts[:3] == ["antes", "ok", "depois"]
    assert texts[3] == "segunda"


async def test_error_path_emits_error_event(env) -> None:
    async with env["build"](_Scripted(boom=True)) as ac:
        res = await ac.post("/chat/stream", json={"message": "oi"})
    assert res.status_code == 200
    names = [n for n, _ in _frames(res.text)]
    assert "error" in names


async def test_oversize_message_guard_lines(env) -> None:
    async with env["build"](_Scripted()) as ac:
        res = await ac.post("/chat/stream", json={"message": "x" * 50_001})
    lines = [json.loads(ln) for ln in res.text.strip().split("\n")]
    assert [ln["type"] for ln in lines] == ["error", "done"]
    assert lines[0]["reason"] == "message_too_large"
    assert lines[0]["detail"].startswith("Message too long (50,001 characters)")
    assert lines[1]["reply"] == "" and lines[1]["messages"] is None
    assert lines[1]["usage"] == {"input_tokens": 0, "output_tokens": 0, "tool_calls": 0, "model": ""}


async def test_slash_command_fast_path(env) -> None:
    async with env["build"](_Scripted()) as ac:
        res = await ac.post("/chat/stream", json={"message": "/help"})
    assert res.status_code == 200
    names = [n for n, _ in _frames(res.text)]
    assert "done" in names


async def test_queued_ack_when_runner_active(env) -> None:
    s = env["sessions"].create()
    runner = _FakeRunner("abc123")
    ctr._running_turns[s.id] = runner  # type: ignore[assignment]
    published: list[tuple[str, dict]] = []
    orig = env["sessions"].publish
    env["sessions"].publish = lambda sid, ev: (published.append((ev.kind, ev.data)), orig(sid, ev))[1]
    try:
        async with env["build"](_Scripted()) as ac:
            res = await ac.post("/chat/stream", json={"message": "mais uma", "session_id": s.id})
    finally:
        ctr._running_turns.pop(s.id, None)
    assert res.status_code == 200
    assert res.text == "event: queued\ndata: " + json.dumps({"qid": "abc123", "session_id": s.id}) + "\n\n"
    assert runner.enqueued[0][0] == "mais uma"
    assert runner.enqueued[0][1]["origin"] == "web"
    enq = [d for k, d in published if k == "user_enqueued"]
    assert enq == [{"type": "user_enqueued", "qid": "abc123", "text": "mais uma", "session_id": s.id}]
    assert env["sessions"].get(s.id).history == []  # nothing persisted by the ack


@pytest.mark.parametrize("body", [
    {"message": "/help"},
    {"message": "olha", "attachments": [{"vault_path": "a.png", "mime_type": "image/png"}]},
])
async def test_409_turn_active_for_slash_or_attachment(env, body) -> None:
    s = env["sessions"].create()
    ctr._running_turns[s.id] = _FakeRunner()  # type: ignore[assignment]
    try:
        async with env["build"](_Scripted()) as ac:
            res = await ac.post("/chat/stream", json={**body, "session_id": s.id})
    finally:
        ctr._running_turns.pop(s.id, None)
    assert res.status_code == 409
    d = res.json()["detail"]
    assert d["reason"] == "turn_active" and d["session_id"] == s.id


async def test_runner_finalized_between_check_and_enqueue_starts_normal_turn(env) -> None:
    s = env["sessions"].create()
    ctr._running_turns[s.id] = _FakeRunner(qid=None)  # type: ignore[assignment]
    try:
        async with env["build"](_Scripted()) as ac:
            res = await ac.post("/chat/stream", json={"message": "oi", "session_id": s.id})
    finally:
        ctr._running_turns.pop(s.id, None)
    names = [n for n, _ in _frames(res.text)]
    assert "queued" not in names and "done" in names


async def test_secret_in_message_is_redacted_unless_bypassed(env) -> None:
    secret = "sk-ant-api03-" + "A" * 40
    async with env["build"](_Scripted()) as ac:
        res = await ac.post("/chat/stream", json={"message": f"key {secret}"})
    sid = dict(_frames(res.text))["done"]["session_id"]
    assert secret not in str(env["sessions"].get(sid).history[0].content)
    async with env["build"](_Scripted()) as ac:
        res = await ac.post("/chat/stream", json={"message": f"key {secret}"},
                            headers={"x-bypass-secret-guard": "1"})
    sid = dict(_frames(res.text))["done"]["session_id"]
    assert secret in str(env["sessions"].get(sid).history[0].content)


async def test_team_round_followups_are_enqueued_and_published(env, monkeypatch) -> None:
    from platform_core.server.routes import chat_stream_turn as cs

    s = env["sessions"].create()
    monkeypatch.setattr(cs, "team_followup_messages",
                        lambda team, msg, project_store=None: [cs.TEAM_MARKER + "@bob"])
    published: list[tuple[str, dict]] = []
    orig = env["sessions"].publish
    env["sessions"].publish = lambda sid, ev: (published.append((ev.kind, ev.data)), orig(sid, ev))[1]
    async with env["build"](_Scripted()) as ac:
        res = await ac.post("/chat/stream", json={"message": "oi", "session_id": s.id})
    enq = [d for k, d in published if k == "user_enqueued"]
    assert len(enq) == 1 and enq[0]["text"] == "@bob" and enq[0]["session_id"] == s.id
    assert "done" in [n for n, _ in _frames(res.text)]


async def test_contextvars_reset_after_stream(env) -> None:
    from platform_core.agent.context import CURRENT_SESSION_ID

    before = CURRENT_SESSION_ID.get()
    async with env["build"](_Scripted()) as ac:
        await ac.post("/chat/stream", json={"message": "oi"})
    assert CURRENT_SESSION_ID.get() == before


async def test_session_id_header_on_new_and_queued_turns(env) -> None:
    async with env["build"](_Scripted()) as ac:
        res = await ac.post("/chat/stream", json={"message": "oi"})
        sid = dict(_frames(res.text))["done"]["session_id"]
        assert res.headers["x-session-id"] == sid
        ctr._running_turns[sid] = _FakeRunner()  # type: ignore[assignment]
        try:
            queued = await ac.post("/chat/stream", json={"message": "mais", "session_id": sid})
        finally:
            ctr._running_turns.pop(sid, None)
    assert queued.headers["x-session-id"] == sid


async def test_active_turns_lists_running_sessions(env) -> None:
    runner = _FakeRunner()
    runner.started_at = datetime(2026, 1, 2, tzinfo=UTC)  # type: ignore[attr-defined]
    ctr._running_turns["s1"] = runner  # type: ignore[assignment]
    try:
        async with env["build"](_Scripted()) as ac:
            res = await ac.get("/chat/turns/active")
    finally:
        ctr._running_turns.pop("s1", None)
    assert res.json() == {"turns": [
        {"session_id": "s1", "started_at": "2026-01-02T00:00:00+00:00", "needs_input": False}
    ]}
