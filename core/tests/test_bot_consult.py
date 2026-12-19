# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Coordinated @mentions: the chat owner consults other bots via bot_consult."""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest

from platform_core.agent import bots
from platform_core.agent.context import (
    ALLOWED_TOOLS,
    CONSULT_GUEST,
    CURRENT_SESSION_ID,
    SUBAGENT_DEPTH,
)
from platform_core.tools import bot_consult_tool as bc

OWNER = SimpleNamespace(id="p-owner", handle="ana", name="Ana")
BETO = SimpleNamespace(id="p-beto", handle="beto", name="Beto")
CARLA = SimpleNamespace(id="p-carla", handle="carla", name="Carla")
COORD = {"id": "main", "handle": "nico", "name": "Nico"}


class FakeProjects:
    def __init__(self):
        self.by_handle = {p.handle: p for p in (OWNER, BETO, CARLA)}

    def get_by_handle(self, h):
        return self.by_handle.get(h)

    def get(self, pid):
        return next((p for p in self.by_handle.values() if p.id == pid), None)

    def get_project_for_session(self, sid):
        return OWNER


class FakeRunner:
    def __init__(self):
        self.calls = []

    async def __call__(self, **kw):
        self.calls.append(kw)
        child = kw["child_session_id"] or f"child-{kw['bot']['handle']}"
        hist = list(kw["history"] or []) + [kw["message"], "reply"]
        return {
            "child_session_id": child,
            "reply": f"{kw['bot']['handle']} says hi",
            "messages": hist,
            "error": None,
        }


@pytest.fixture
def parent_session():
    tok = CURRENT_SESSION_ID.set("parent-1")
    yield "parent-1"
    CURRENT_SESSION_ID.reset(tok)
    bc.end_consults("parent-1")


async def _call(args, runner, **kw):
    return json.loads(
        await bc.handle_bot_consult(
            args, runner=runner, project_store=FakeProjects(), coordinator=COORD, **kw
        )
    )


async def test_consult_resolves_and_returns_reply(parent_session):
    r = FakeRunner()
    out = await _call({"bot": "@beto", "message": "what do you think?"}, r)
    assert out["ok"] and out["reply"] == "beto says hi"
    assert out["bot"]["handle"] == "beto"
    call = r.calls[0]
    assert call["project_id"] == "p-beto" and call["guest_coordinator"] is False
    assert call["child_session_id"] is None and call["parent_session_id"] == "parent-1"


async def test_second_round_reuses_child_and_history(parent_session):
    r = FakeRunner()
    await _call({"bot": "beto", "message": "1"}, r)
    await _call({"bot": "carla", "message": "x"}, r)
    await _call({"bot": "beto", "message": "2"}, r)
    third = r.calls[2]
    assert third["child_session_id"] == "child-beto"
    assert third["history"] == ["1", "reply"]
    # A different bot gets its own child.
    assert r.calls[1]["child_session_id"] is None


async def test_end_consults_resets_the_group(parent_session):
    r = FakeRunner()
    await _call({"bot": "beto", "message": "1"}, r)
    bc.end_consults("parent-1")
    await _call({"bot": "beto", "message": "2"}, r)
    assert r.calls[1]["child_session_id"] is None


async def test_coordinator_is_consulted_as_guest(parent_session):
    r = FakeRunner()
    out = await _call({"bot": "@nico", "message": "oi"}, r)
    assert out["ok"]
    assert r.calls[0]["guest_coordinator"] is True and r.calls[0]["project_id"] is None


async def test_refusals(parent_session):
    r = FakeRunner()
    assert not (await _call({"bot": "ana", "message": "x"}, r))["ok"]  # self
    assert not (await _call({"bot": "zeca", "message": "x"}, r))["ok"]  # unknown
    assert not (await _call({"bot": "beto", "message": " "}, r))["ok"]  # empty
    assert not (
        await _call({"bot": "nico", "message": "x"}, r, is_coordinator_session=lambda s: True)
    )["ok"]  # coordinator consulting itself
    tok = SUBAGENT_DEPTH.set(1)
    try:
        out = await _call({"bot": "beto", "message": "x"}, r)
    finally:
        SUBAGENT_DEPTH.reset(tok)
    assert not out["ok"] and "cannot consult" in out["error"]
    assert r.calls == []


async def test_per_turn_cap(parent_session):
    r = FakeRunner()
    for _ in range(bc.MAX_CONSULTS_PER_TURN):
        assert (await _call({"bot": "beto", "message": "x"}, r))["ok"]
    out = await _call({"bot": "beto", "message": "x"}, r)
    assert not out["ok"] and "limit" in out["error"]


# ── directive + team gate ────────────────────────────────────────────────


def test_resolve_mention_targets_dedupes_and_skips_self():
    targets = bots.resolve_mention_targets(
        "@beto @ana e @carla, @beto de novo, @nico",
        own_project_id="p-owner",
        project_store=FakeProjects(),
        coordinator=COORD,
    )
    assert [(k, getattr(v, "handle", None) or v["handle"]) for k, v in targets] == [
        ("bot", "beto"), ("bot", "carla"), ("coordinator", "nico"),
    ]
    text = bots.consult_directive_for(targets)
    assert "bot_consult" in text and "@beto (Beto)" in text and "@nico (Nico)" in text
    assert bots.consult_directive_for([]) == ""


def test_session_has_team(tmp_path):
    db = tmp_path / "s.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE sessions (id TEXT, team TEXT)")
    con.execute("INSERT INTO sessions VALUES ('t', '{\"members\": [\"a\"]}'), ('n', NULL)")
    con.commit()
    con.close()
    assert bots.session_has_team("t", db_path=db) is True
    assert bots.session_has_team("n", db_path=db) is False
    assert bots.session_has_team("missing", db_path=db) is False


# ── runner: child context ─────────────────────────────────────────────────


async def test_runner_child_context_and_events(monkeypatch):
    from platform_core.server import app_subagents as subs

    seen = {}

    class FakeAgent:
        def __init__(self, **kw):
            pass

        async def run_turn_stream(self, message, *, history, session_id):
            seen.update(
                allowed=ALLOWED_TOOLS.get(None),
                guest=CONSULT_GUEST.get(False),
                depth=SUBAGENT_DEPTH.get(),
                sid=CURRENT_SESSION_ID.get(),
                history=history,
            )
            yield {"type": "tool_exec_start", "name": "vault_read", "call_id": "c1"}
            yield {"type": "delta", "text": "hello"}
            yield {"type": "done", "messages": ["m"]}

    monkeypatch.setattr(subs, "Agent", FakeAgent)
    registry = SimpleNamespace(_handlers={"vault_read": 1, "ask_user": 1, "bot_consult": 1})
    parent = SimpleNamespace(
        _nexus_provider=None, _registry=registry, _provider_registry=None,
        _nexus_cfg=None, _home=None, _permissions=None,
    )
    published, replaced = [], {}

    class Store:
        def create_child(self, **kw):
            assert kw["project_id"] == "p-beto" and kw["hidden"] is True
            return SimpleNamespace(id="child-1")

        def publish(self, sid, ev):
            published.append((sid, ev.kind, ev.data))

        def replace_history(self, sid, msgs):
            replaced[sid] = msgs

    tracker = SimpleNamespace(start=lambda **kw: "job", done=lambda *a, **kw: None)
    runner = subs.create_bot_consult_runner(
        agent=parent, sessions=Store(), job_tracker=tracker, publish_job_event=None
    )
    out = await runner(
        parent_session_id="parent-1", bot={"id": "p-beto", "handle": "beto", "name": "Beto"},
        project_id="p-beto", guest_coordinator=True, message="oi", consult_id="k",
        child_session_id=None, history=None,
    )
    assert out == {"child_session_id": "child-1", "reply": "hello", "messages": ["m"], "error": None}
    assert seen["allowed"] == frozenset({"vault_read"})
    assert seen["guest"] is True and seen["depth"] == 1 and seen["sid"] == "child-1"
    assert replaced == {"child-1": ["m"]}
    phases = [d["phase"] for sid, kind, d in published]
    assert all(sid == "parent-1" and kind == "bot_dialog" for sid, kind, _ in published)
    assert phases == ["ask", "tool", "delta", "done"]
    # Context vars restored.
    assert CONSULT_GUEST.get(False) is False and SUBAGENT_DEPTH.get() == 0
