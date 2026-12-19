# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""POST /chat/{id}/retry-with: rollback da última troca + novo turno com overrides."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from platform_core.agent.llm import ChatMessage, ContentPart, Role
from platform_core.server.routes import chat_retry
from platform_core.server.routes.chat_retry import next_reasoning, router
from platform_core.server.session_store import SessionStore


class _Tracker:
    pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    store = SessionStore(db_path=tmp_path / "s.sqlite")
    app = FastAPI()
    app.state.agent = object()
    app.state.sessions = store
    app.state.job_tracker = _Tracker()
    app.include_router(router)

    captured: list = []

    async def _fake_stream(req, request, a, store_, tracker):
        captured.append((req, list(store_.get(req.session_id).history)))

        async def _gen():
            yield "event: done\ndata: {}\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    monkeypatch.setattr(
        "platform_core.server.routes.chat_stream.chat_stream_route", _fake_stream
    )
    chat_retry._LAST_REASONING.clear()
    return TestClient(app), store, captured


def _seed(store, messages):
    s = store.get_or_create(None)
    store.replace_history(s.id, messages)
    return s.id


def _u(t):
    return ChatMessage(role=Role.USER, content=t)


def _a(t):
    return ChatMessage(role=Role.ASSISTANT, content=t)


def test_rollback_removes_only_last_exchange(env):
    client, store, captured = env
    sid = _seed(store, [
        _u("um"), _a("r1"), _u("dois"),
        ChatMessage(role=Role.ASSISTANT, content=None),
        ChatMessage(role=Role.TOOL, content="x", tool_call_id="t1", name="n"),
        _a("r2"),
    ])
    r = client.post(f"/chat/{sid}/retry-with", json={"reasoning": "high"})
    assert r.status_code == 200
    req, history_at_stream = captured[0]
    assert [m.content for m in history_at_stream] == ["um", "r1"]
    assert req.message == "dois"
    assert req.reasoning == "high"
    assert req.model is None


def test_routing_maps_to_strategy_model(env):
    client, store, captured = env
    sid = _seed(store, [_u("oi"), _a("ola")])
    assert client.post(f"/chat/{sid}/retry-with", json={"routing": "performance"}).status_code == 200
    assert captured[0][0].model == "strategy:performance"
    assert captured[0][1] == []


def test_attachments_preserved(env):
    client, store, captured = env
    parts = [
        ContentPart(kind="text", text="olha"),
        ContentPart(kind="image", vault_path="uploads/a.png", mime_type="image/png"),
    ]
    sid = _seed(store, [ChatMessage(role=Role.USER, content=parts), _a("ok")])
    client.post(f"/chat/{sid}/retry-with", json={})
    req = captured[0][0]
    assert req.message == "olha"
    assert [(x.vault_path, x.mime_type) for x in req.attachments] == [("uploads/a.png", "image/png")]


@pytest.mark.parametrize(
    "last,expected",
    [(None, "high"), ("auto", "high"), ("off", "low"), ("low", "medium"),
     ("medium", "high"), ("high", "max"), ("max", "max")],
)
def test_higher_ladder(last, expected):
    assert next_reasoning(last) == expected


def test_higher_uses_last_effective(env):
    client, store, captured = env
    sid = _seed(store, [_u("oi"), _a("ola")])
    chat_retry.remember_reasoning(sid, "medium")
    client.post(f"/chat/{sid}/retry-with", json={"reasoning": "higher"})
    assert captured[0][0].reasoning == "high"
    # sem histórico de raciocínio: high
    chat_retry._LAST_REASONING.clear()
    sid2 = _seed(store, [_u("oi"), _a("ola")])
    client.post(f"/chat/{sid2}/retry-with", json={"reasoning": "higher"})
    assert captured[1][0].reasoning == "high"


def test_retry_of_echoed(env):
    client, store, _ = env
    sid = _seed(store, [_u("um"), _a("r1"), _u("dois"), _a("r2")])
    r = client.post(f"/chat/{sid}/retry-with", json={})
    assert r.headers["x-nexus-retry-of"] == "2"
    first = r.text.split("\n\n")[0]
    assert first.startswith("event: retry_of\n")
    assert json.loads(first.split("data: ", 1)[1]) == {"session_id": sid, "seq": 2}


def test_409_while_running_keeps_history(env, monkeypatch):
    client, store, captured = env
    sid = _seed(store, [_u("oi"), _a("ola")])
    monkeypatch.setattr(
        "platform_core.server.services.chat_turn_runner.get_running_turn", lambda _s: object()
    )
    r = client.post(f"/chat/{sid}/retry-with", json={})
    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "turn_active"
    assert len(store.get(sid).history) == 2
    assert captured == []


def test_404_unknown_session(env):
    client, _, _ = env
    assert client.post("/chat/nope/retry-with", json={}).status_code == 404


@pytest.mark.parametrize("body", [{"reasoning": "ultra"}, {"routing": "cheap"}, {"reasoning": 3}])
def test_422_invalid_override(env, body):
    client, store, _ = env
    sid = _seed(store, [_u("oi"), _a("ola")])
    assert client.post(f"/chat/{sid}/retry-with", json=body).status_code == 422
    assert len(store.get(sid).history) == 2


def test_409_nothing_to_retry(env):
    client, store, _ = env
    sid = _seed(store, [])
    r = client.post(f"/chat/{sid}/retry-with", json={})
    assert r.status_code == 409
    assert r.json()["detail"]["reason"] == "nothing_to_retry"
