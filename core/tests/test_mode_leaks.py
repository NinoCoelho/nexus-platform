# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Plan-mode leak fixes: persisted session mode, queued turns, vault bypasses, phase gate."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import platform_core.vault as vault_module
from platform_core import vault_plans as vp
from platform_core.agent.chat_mode import CURRENT_MODE, current_mode
from platform_core.agent.context import CURRENT_SESSION_ID
from platform_core.server.services.hitl_resume import drive_parked_resume, prepare_parked_resume
from platform_core.server.session_store import SessionStore
from platform_core.tools import history_recall_tool
from platform_core.tools.plan_tool import handle_plan_tool


@pytest.fixture
def store(tmp_path):
    return SessionStore(db_path=tmp_path / "sessions.sqlite")


@pytest.fixture
def vault(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    monkeypatch.setattr(vault_module, "_VAULT_ROOT", root)
    return root


# ---------------------------------------------------------------- 1. session mode


def test_resolve_mode_explicit_wins_and_persists(store):
    s = store.get_or_create(None)
    assert store.get_mode(s.id) == "auto"
    assert store.resolve_mode(s.id, None) == "auto"
    assert store.resolve_mode(s.id, "plan") == "plan"
    assert store.get_mode(s.id) == "plan"
    assert store.resolve_mode(s.id, None) == "plan"  # no mode => last
    assert store.resolve_mode(s.id, "auto") == "auto"  # explicit auto wins
    assert store.get_mode(s.id) == "auto"
    assert store.resolve_mode(s.id, "bogus") == "auto"  # invalid => auto
    assert store.get_mode("missing") == "auto"


def test_execute_is_per_turn_and_never_persisted(store):
    s = store.get_or_create(None)
    assert store.resolve_mode(s.id, "plan") == "plan"
    assert store.resolve_mode(s.id, "execute") == "execute"  # applies to this turn
    assert store.get_mode(s.id) == "plan"  # stored mode unchanged
    store.set_mode(s.id, "execute")  # even a direct write is clamped
    assert store.get_mode(s.id) == "auto"


def test_legacy_stored_execute_reads_as_auto(store):
    s = store.get_or_create(None)
    store._loom._db.execute("UPDATE sessions SET mode = 'execute' WHERE id = ?", (s.id,))
    store._loom._db.commit()
    assert store.get_mode(s.id) == "auto"
    assert store.resolve_mode(s.id, None) == "auto"


def _park(store, sid, rid="r1"):
    store.persist_hitl_pending(
        session_id=sid, request_id=rid, tool_call_id="t", kind="choice", prompt="Q?",
        choices=["Continue", "Stop"], fields=None, form_title=None, form_description=None,
        default=None, timeout_seconds=300,
    )
    store.update_hitl_pending_snapshot(rid, json.dumps([{"role": "user", "content": "x"}]))


@pytest.mark.parametrize("parked, expected", [("execute", "execute"), ("plan", "plan")])
async def test_resume_keeps_the_parked_execute_turn(store, parked, expected):
    s = store.get_or_create(None)
    store.set_mode(s.id, "plan")
    _park(store, s.id)
    store.set_hitl_pending_mode("r1", parked)
    prepared = await prepare_parked_resume(store, session_id=s.id, request_id="r1", raw_answer="Continue")
    assert prepared.mode == expected


async def test_resume_keeps_plan_mode(store):
    s = store.get_or_create(None)
    store.set_mode(s.id, "plan")
    _park(store, s.id)
    seen: list[str] = []

    class FakeAgent:
        async def continue_after_hitl(self, *, session_id, request_id, answer):
            seen.append(current_mode())
            yield {"type": "done", "session_id": session_id, "reply": "ok", "trace": [],
                   "skills_touched": [], "iterations": 1, "usage": {}, "messages": None}

    prepared = await prepare_parked_resume(store, session_id=s.id, request_id="r1", raw_answer="Continue")
    assert prepared is not None and prepared.mode == "plan"
    [e async for e in drive_parked_resume(FakeAgent(), store, prepared)]
    assert seen == ["plan"]
    assert current_mode() == "auto"  # no leak to the caller


def test_retry_with_passes_session_mode(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse
    from fastapi.testclient import TestClient

    from platform_core.agent.llm import ChatMessage, Role
    from platform_core.server.routes.chat_retry import router

    st = SessionStore(db_path=tmp_path / "s.sqlite")
    app = FastAPI()
    app.state.agent = object()
    app.state.sessions = st
    app.state.job_tracker = object()
    app.include_router(router)
    captured: list = []

    async def _fake(req, request, a, store_, tracker):
        captured.append(req)

        async def _gen():
            yield "event: done\ndata: {}\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    monkeypatch.setattr("platform_core.server.routes.chat_stream.chat_stream_route", _fake)
    s = st.get_or_create(None)
    st.replace_history(s.id, [ChatMessage(role=Role.USER, content="hi"),
                              ChatMessage(role=Role.ASSISTANT, content="yo")])
    st.set_mode(s.id, "plan")
    r = TestClient(app).post(f"/chat/{s.id}/retry-with", json={"reasoning": "high"})
    assert r.status_code == 200
    assert captured[0].mode == "plan"


# ---------------------------------------------------------------- 2. queued turns


async def test_queued_turn_runs_in_its_own_mode(store):
    from platform_core.server.services.chat_turn_runner import ChatTurnRunner

    s = store.create()
    seen: list[tuple[str, str]] = []

    async def _stream(*_a, **_k):
        seen.append((current_mode(), CURRENT_MODE.get()))
        yield {"type": "done", "reply": "ok", "messages": [], "usage": {}}

    runner = ChatTurnRunner(
        agent=SimpleNamespace(run_turn_stream=_stream),  # type: ignore[arg-type]
        store=store, session_id=s.id, message="first", context="", model_id="",
        pre_turn_history=[], attachment_parts=None, resume_working_messages=None,
        tracker=SimpleNamespace(done=lambda *a, **k: None),  # type: ignore[arg-type]
        turn_job_id="job", publish_job_event=None, mode="auto",
    )
    q_plan = runner.enqueue("second", mode="plan")
    q_exec = runner.enqueue("third", mode="execute")
    inherit = runner.enqueue("fourth")  # no mode => the running turn's (auto)
    assert q_plan and q_exec and inherit
    # a different mode never gets injected mid-turn
    assert [q.chain_only for q in runner.queue] == [True, True, False]
    await runner.start()
    assert [m for m, _ in seen] == ["auto", "plan", "execute", "auto"]
    assert current_mode() == "auto"


async def test_enqueue_execute_during_plan_chains_and_runs_execute(store):
    from platform_core.server.services.chat_turn_runner import ChatTurnRunner

    s = store.create()
    seen: list[tuple[str, str]] = []

    async def _stream(*_a, **_k):
        seen.append((current_mode(), runner.message))
        yield {"type": "done", "reply": "ok", "messages": [], "usage": {}}

    runner = ChatTurnRunner(
        agent=SimpleNamespace(run_turn_stream=_stream),  # type: ignore[arg-type]
        store=store, session_id=s.id, message="plan it", context="", model_id="",
        pre_turn_history=[], attachment_parts=None, resume_working_messages=None,
        tracker=SimpleNamespace(done=lambda *a, **k: None),  # type: ignore[arg-type]
        turn_job_id="job", publish_job_event=None, mode="plan",
    )
    assert runner.enqueue("vai", mode="execute")
    assert runner.queue[0].chain_only is True and runner.queue[0].mode == "execute"
    await runner.start()
    assert seen == [("plan", "plan it"), ("execute", "vai")]
    assert current_mode() == "auto"


async def test_enqueue_with_unset_runner_mode_reads_session_mode(store):
    """Runner built without a mode: the first enqueue resolves the stored mode
    (not None), so an Execute message still chains behind a Plan turn."""
    from platform_core.server.services.chat_turn_runner import ChatTurnRunner

    s = store.create()
    store.set_mode(s.id, "plan")
    runner = ChatTurnRunner(
        agent=SimpleNamespace(run_turn_stream=None),  # type: ignore[arg-type]
        store=store, session_id=s.id, message="x", context="", model_id="",
        pre_turn_history=[], attachment_parts=None, resume_working_messages=None,
        tracker=SimpleNamespace(done=lambda *a, **k: None),  # type: ignore[arg-type]
        turn_job_id="job", publish_job_event=None,
    )
    assert runner.enqueue("vai", mode="execute")
    assert runner.queue[0].chain_only is True


async def test_runner_without_mode_uses_session_mode(store):
    from platform_core.server.services.chat_turn_runner import ChatTurnRunner

    s = store.create()
    store.set_mode(s.id, "plan")
    seen: list[str] = []

    async def _stream(*_a, **_k):
        seen.append(current_mode())
        yield {"type": "done", "reply": "ok", "messages": [], "usage": {}}

    runner = ChatTurnRunner(
        agent=SimpleNamespace(run_turn_stream=_stream),  # type: ignore[arg-type]
        store=store, session_id=s.id, message="x", context="", model_id="",
        pre_turn_history=[], attachment_parts=None, resume_working_messages=None,
        tracker=SimpleNamespace(done=lambda *a, **k: None),  # type: ignore[arg-type]
        turn_job_id="job", publish_job_event=None,
    )
    await runner.start()
    assert seen == ["plan"]


# ---------------------------------------------------------------- 3. vault bypasses


def _in_plan(fn, *a):
    tok = CURRENT_MODE.set("plan")
    try:
        return fn(*a)
    finally:
        CURRENT_MODE.reset(tok)


def test_assert_vault_writable(vault):
    from platform_core.vault_rules import ReservedPathError

    vault_module.assert_vault_writable("notes/x.md")  # auto: no-op
    with pytest.raises(ReservedPathError):
        _in_plan(vault_module.assert_vault_writable, "notes/x.md")
    with pytest.raises(ReservedPathError):
        _in_plan(vault_module.assert_vault_writable, "plans/../x.md")
    _in_plan(vault_module.assert_vault_writable, "plans/p.md")


def test_csv_writers_blocked_in_plan_mode(vault):
    from platform_core import vault_csv
    from platform_core.vault_rules import ReservedPathError

    f = vault / "data.csv"
    f.write_text("a,b\n1,2\n", encoding="utf-8", newline="")
    before = f.read_bytes()
    for fn, args in (
        (vault_csv.csv_append_row, ("data.csv", {"a": "9"})),
        (vault_csv.csv_update_cell, ("data.csv", 0, "a", "z")),
        (vault_csv.csv_delete_row, ("data.csv", 0)),
        (vault_csv.csv_set_schema, ("data.csv", [{"name": "a"}])),
    ):
        with pytest.raises(ReservedPathError):
            _in_plan(fn, *args)
        assert f.read_bytes() == before
    # auto stays functional and byte-identical in format
    vault_csv.csv_append_row("data.csv", {"a": "3", "b": "4"})
    assert f.read_bytes() == b"a,b\r\n1,2\r\n3,4\r\n"


def test_create_folder_blocked_in_plan_mode(vault):
    from platform_core.vault_rules import ReservedPathError

    with pytest.raises(ReservedPathError):
        _in_plan(vault_module.create_folder, "newdir")
    assert not (vault / "newdir").exists()
    vault_module.create_folder("newdir")
    assert (vault / "newdir").is_dir()


def test_ocr_sidecar_not_written_in_plan_mode(vault):
    from platform_core.tools import ocr_tool

    img = vault / "img.png"
    img.write_bytes(b"x")
    _in_plan(ocr_tool._write_cached, img, "text")
    assert not (vault / "img.png.ocr.txt").exists()
    ocr_tool._write_cached(img, "text")
    assert (vault / "img.png.ocr.txt").read_text() == "text"


def test_plan_tool_policy_in_plan_mode():
    from platform_core.agent import mode_policy as mp

    for a in ("create", "get", "get_active"):
        assert mp.allows("plan", {"action": a})
    for a in ("update_step", "advance_phase", "approve_phase", "set_status"):
        assert not mp.allows("plan", {"action": a})
        assert a in mp.MUTATING["plan"]


# ---------------------------------------------------------------- 4. phase gate

PHASES = [
    {"name": "Discover", "gate": "auto", "steps": ["a"], "exit_check": "known"},
    {"name": "Act", "gate": "user", "steps": ["c"], "exit_check": "done"},
]


@pytest.fixture
def planenv(vault, store, monkeypatch):
    monkeypatch.setattr(history_recall_tool, "_STORE_REF", store)
    s = store.get_or_create(None)
    tok = CURRENT_SESSION_ID.set(s.id)
    yield store, s.id
    CURRENT_SESSION_ID.reset(tok)


def call(**kw):
    return json.loads(handle_plan_tool(kw))


def _answer(store, sid, rid, answer, *, kind="choice", status="answered", choices=("Continue", "Stop")):
    store._record_hitl_pending(sid, {"request_id": rid, "kind": kind, "prompt": "go?", "choices": list(choices)})
    store._mark_hitl_resolved(rid, status=status, answer=answer)


def _ready():
    out = call(action="create", title="T", context="c", phases=PHASES)
    assert out["ok"]
    call(action="update_step", step="1.1", status="done")
    return out["path"]


def test_gate_refuses_without_approval(planenv):
    path = _ready()
    out = call(action="advance_phase")
    assert not out["ok"] and "gate=user" in out["error"]
    assert not call(action="advance_phase", force=True)["ok"]
    assert vp.read_plan(path).current_phase == 1


def test_approve_refused_without_user_answer(planenv):
    store, sid = planenv
    _ready()
    out = call(action="approve_phase")
    assert not out["ok"] and "ask_user" in out["error"]
    # an auto (yolo) answer, a confirm, free text and a negative choice never count
    _answer(store, sid, "a1", "Continue", status="auto_answered")
    _answer(store, sid, "a2", "Continue", kind="confirm")
    _answer(store, sid, "a3", "whatever", choices=("Continue", "Stop"))
    _answer(store, sid, "a4", "Stop")
    assert not call(action="approve_phase")["ok"]
    assert not call(action="advance_phase")["ok"]


def test_approve_then_advance_and_single_use(planenv):
    store, sid = planenv
    path = _ready()
    _answer(store, sid, "ok1", "Continue")
    out = call(action="approve_phase")
    assert out["ok"] and out["approved_phase"] == 2
    plan = vp.read_plan(path)
    assert plan.approved_phase == 2 and plan.approved_by == "ok1"
    text = vault_module.read_file(path)["content"]
    assert "approved_phase: 2" in text and "phase 2 approved by user" in text
    out = call(action="advance_phase")
    assert out["ok"] and out["current_phase"] == 2
    # the same answer cannot approve again
    assert not call(action="approve_phase")["ok"]


def test_approve_answer_of_other_session_ignored(planenv):
    store, _sid = planenv
    _ready()
    other = store.get_or_create(None)
    _answer(store, other.id, "x1", "Continue")
    assert not call(action="approve_phase")["ok"]


def test_approve_plan_route(vault):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from platform_core.server.routes.plans import router

    path, plan = vp.create_plan("Route", "c", PHASES, "sess")
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    r = c.post("/plans/approve-plan", json={"path": path})
    assert r.status_code == 200 and r.json() == {"ok": True, "path": path, "status": "approved"}
    assert vp.read_plan(path).status == "approved"
    assert "approved by user" in vp.read_plan(path).log[-1]
    assert c.post("/plans/approve-plan", json={"path": path}).status_code == 200  # idempotent
    assert c.post("/plans/approve-plan", json={"path": "plans/none.md"}).status_code == 404
    assert c.post("/plans/approve-plan", json={"path": "plans/../x.md"}).status_code == 400
    p2 = vp.read_plan(path)
    vp.set_status(p2, "abandoned")
    vp.write_plan(path, p2)
    assert c.post("/plans/approve-plan", json={"path": path}).status_code == 409


def test_cancel_plan_route(vault):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from platform_core.server.routes.plans import router

    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    p_draft, _ = vp.create_plan("Draft", "c", PHASES, "sess")
    r = c.post("/plans/cancel-plan", json={"path": p_draft})
    assert r.status_code == 200 and r.json() == {"ok": True, "path": p_draft, "status": "abandoned"}
    assert "cancelled by user" in vp.read_plan(p_draft).log[-1]
    assert c.post("/plans/cancel-plan", json={"path": p_draft}).status_code == 409  # already abandoned
    p_appr, plan = vp.create_plan("Appr", "c", PHASES, "sess")
    vp.set_status(plan, "approved")
    vp.write_plan(p_appr, plan)
    assert c.post("/plans/cancel-plan", json={"path": p_appr}).status_code == 200
    p_exec, plan = vp.create_plan("Exec", "c", PHASES, "sess")
    vp.set_status(plan, "executing")
    vp.write_plan(p_exec, plan)
    assert c.post("/plans/cancel-plan", json={"path": p_exec}).status_code == 409
    assert vp.read_plan(p_exec).status == "executing"
    assert c.post("/plans/cancel-plan", json={"path": "plans/none.md"}).status_code == 404
    assert c.post("/plans/cancel-plan", json={"path": "plans/../x.md"}).status_code == 400


# ---------------------------------------------------------------- 4. session mode route


def _mode_client(store):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from platform_core.server.routes.sessions import router

    app = FastAPI()
    app.state.sessions = store
    app.include_router(router)
    return TestClient(app)


def test_session_mode_get_put_roundtrip(store):
    c = _mode_client(store)
    s = store.get_or_create(None)
    assert c.get(f"/sessions/{s.id}").json()["mode"] == "auto"
    r = c.put(f"/sessions/{s.id}/mode", json={"mode": "plan"})
    assert r.status_code == 200 and r.json() == {"session_id": s.id, "mode": "plan"}
    assert c.get(f"/sessions/{s.id}").json()["mode"] == "plan"
    assert store.get_mode(s.id) == "plan"
    for bad in ({"mode": "bogus"}, {}, {"mode": 3}, {"mode": "execute"}):
        assert c.put(f"/sessions/{s.id}/mode", json=bad).status_code == 422
    assert store.get_mode(s.id) == "plan"  # invalid never normalizes to auto
    assert c.put("/sessions/nope/mode", json={"mode": "plan"}).status_code == 404


async def test_resume_picks_up_mode_put_after_park(store):
    c = _mode_client(store)
    s = store.get_or_create(None)
    store.set_mode(s.id, "plan")
    _park(store, s.id)
    assert c.put(f"/sessions/{s.id}/mode", json={"mode": "auto"}).status_code == 200
    seen: list[str] = []

    class FakeAgent:
        async def continue_after_hitl(self, *, session_id, request_id, answer):
            seen.append(current_mode())
            yield {"type": "done", "session_id": session_id, "reply": "ok", "trace": [],
                   "skills_touched": [], "iterations": 1, "usage": {}, "messages": None}

    prepared = await prepare_parked_resume(store, session_id=s.id, request_id="r1", raw_answer="Continue")
    assert prepared is not None and prepared.mode == "auto"
    [e async for e in drive_parked_resume(FakeAgent(), store, prepared)]
    assert seen == ["auto"]
