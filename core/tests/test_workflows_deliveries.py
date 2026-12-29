# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The worker side of the gateway's event queue: match, deliver once, status, rate limit."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_core.server.routes.event_deliveries import router
from platform_core.workflows import WorkflowStore
from platform_core.workflows.service import MAX_RUNS_PER_MINUTE, WorkflowService


def wf_yaml(wid: str, trigger: str = "{type: m365, event: mail.received}", tool: str = "echo") -> str:
    return f"id: {wid}\ntriggers:\n  - {trigger}\nstages:\n  - {{id: s, type: tool, tool: {tool}}}\n"


MAIL = {"event": "mail.received", "id": "m1", "subject": "Hi", "from_address": "a@x.com"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    state = {"allowed": True, "boom": False, "hold": None}
    calls: list[str] = []

    async def tool_call(name, args):
        calls.append(name)
        if state["hold"] is not None:
            await state["hold"].wait()
        if state["boom"]:
            raise ValueError("nope")
        return "ok"

    store = WorkflowStore(tmp_path / "wf.db")
    svc = WorkflowService(store, lambda: vault, tool_call=tool_call, allowed=lambda: state["allowed"])
    yield svc, state, calls
    store.close()


def add(svc: WorkflowService, wid: str, **kw) -> None:
    svc.save(wid, wf_yaml(wid, **kw))
    svc.set_enabled(wid, True)


async def settle(svc: WorkflowService) -> None:
    while svc._tasks:
        await asyncio.gather(*list(svc._tasks.values()))


def test_match_lists_only_enabled_workflows_whose_trigger_fits(env):
    svc, _, _ = env
    add(svc, "wanted")
    add(svc, "other", trigger="{type: m365, event: mail.received, from: 'boss@x.com'}")
    svc.save("idle", wf_yaml("idle"))
    assert svc.match_event("m365.event", MAIL) == ["wanted"]


async def test_a_delivery_runs_once_however_often_it_is_sent(env):
    svc, _, calls = env
    add(svc, "a")
    first = await svc.deliver("d1", "a", "m365.event", MAIL)
    assert first["state"] == "running"
    await settle(svc)
    again = await svc.deliver("d1", "a", "m365.event", MAIL)
    assert again == {"run_id": first["run_id"], "state": "ok"} and calls == ["echo"]
    assert svc.delivery_status("nope") is None


async def test_a_failed_run_reports_its_error(env):
    svc, state, _ = env
    add(svc, "a")
    state["boom"] = True
    await svc.deliver("d1", "a", "m365.event", MAIL)
    await settle(svc)
    got = svc.delivery_status("d1")
    assert got["state"] == "failed" and got["error_code"] == "ValueError" and "nope" in got["error"]


async def test_a_run_nobody_is_executing_is_reported_as_interrupted(env, tmp_path):
    svc, state, calls = env
    add(svc, "a")
    state["hold"] = asyncio.Event()
    await svc.deliver("d1", "a", "m365.event", MAIL)
    assert svc.delivery_status("d1")["state"] == "running"
    restarted = WorkflowService(svc.store, svc._vault_root, tool_call=None)  # no task knows the run
    assert restarted.delivery_status("d1")["error_code"] == "interrupted"
    state["hold"].set()
    await settle(svc)
    assert calls == ["echo"]


async def test_blocked_deliveries_name_what_blocks_them_and_start_nothing(env):
    svc, state, calls = env
    add(svc, "a")
    assert (await svc.deliver("d1", "ghost", "m365.event", MAIL))["block_key"] == "workflow:ghost"
    svc.set_enabled("a", False)
    assert (await svc.deliver("d1", "a", "m365.event", MAIL))["error_code"] == "workflow_disabled"
    state["allowed"] = False
    assert (await svc.deliver("d1", "a", "m365.event", MAIL))["block_key"] == "policy:can_workflows"
    state["allowed"] = True
    svc.set_enabled("a", True)
    for n in range(MAX_RUNS_PER_MINUTE):
        assert (await svc.deliver(f"r{n}", "a", "m365.event", MAIL))["state"] == "running"
    assert (await svc.deliver("over", "a", "m365.event", MAIL))["block_key"] == "rate:a"
    await settle(svc)
    assert len(calls) == MAX_RUNS_PER_MINUTE and svc.store.run_by_delivery("over") is None


async def test_outbox_events_over_the_limit_wait_instead_of_being_dropped(env):
    svc, _, calls = env
    add(svc, "a", trigger="{type: vault, path: '*.md'}")
    add(svc, "b", trigger="{type: vault, path: 'n2*.md'}")
    for n in range(MAX_RUNS_PER_MINUTE + 5):
        svc.emit("vault.changed", {"path": f"n{n}.md"})
    await svc.dispatch_pending()
    await settle(svc)
    runs = lambda wid: len(svc.store.list_runs(wid, limit=100))  # noqa: E731
    assert runs("a") == MAX_RUNS_PER_MINUTE and runs("b") == 6  # n2, n20..n24
    assert [e for e in svc.store.pending_events() if e["kind"] == "vault.changed"] == []  # deferred: not due yet
    # a minute later: the limit window is empty again and the deferral has passed
    svc.store._db.execute("UPDATE workflow_runs SET created_at='2000-01-01T00:00:00Z'")
    svc.store._db.execute("UPDATE workflow_outbox SET not_before='2000-01-01T00:00:00Z' WHERE not_before IS NOT NULL")
    svc.store._db.commit()
    await svc.dispatch_pending()
    await settle(svc)
    assert runs("a") == MAX_RUNS_PER_MINUTE + 5 and runs("b") == 6  # b did not run again
    assert len(calls) == runs("a") + runs("b")


def test_an_old_database_gets_the_new_columns(tmp_path):
    import sqlite3

    db = sqlite3.connect(tmp_path / "old.db")
    db.executescript(
        "CREATE TABLE workflow_runs (id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, def_hash TEXT NOT NULL,"
        " status TEXT NOT NULL, trigger_json TEXT NOT NULL DEFAULT '{}', owner TEXT, created_at TEXT NOT NULL,"
        " updated_at TEXT NOT NULL);"
        "CREATE TABLE workflow_outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,"
        " payload_json TEXT NOT NULL, depth INTEGER NOT NULL DEFAULT 0, origin_wf TEXT,"
        " status TEXT NOT NULL DEFAULT 'NEW', note TEXT, created_at TEXT NOT NULL);"
        "INSERT INTO workflow_outbox (kind, payload_json, created_at) VALUES ('vault.changed', '{}', '2026-01-01');"
    )
    db.close()
    store = WorkflowStore(tmp_path / "old.db")
    assert store.pending_events()[0]["fired"] == []
    assert store.run_by_delivery("x") is None
    store.close()


def test_routes_validate_and_answer(env):
    svc, _, _ = env
    add(svc, "a")
    app = FastAPI()
    app.include_router(router)
    app.state.workflow_service = svc
    c = TestClient(app)
    body = {"source": "m365", "event": "mail.received", "payload": {"id": "m1"}}
    assert c.post("/internal/events/match", json=body).json() == {"workflows": ["a"]}
    assert c.post("/internal/events/match", json={**body, "source": "x"}).status_code == 422
    assert c.post("/internal/events/match", json={**body, "payload": {"v": "x" * 20000}}).status_code == 413
    sent = c.post("/internal/events/deliveries", json={**body, "delivery_id": "d1", "workflow_id": "a"})
    assert sent.json()["state"] == "running"
    assert c.get("/internal/events/deliveries/d1").json()["run_id"] == sent.json()["run_id"]
    assert c.get("/internal/events/deliveries/zz").status_code == 404


# -- blocks and retry ----------------------------------------------------------


def gmail_wf(wid: str) -> str:
    return (f"id: {wid}\ntriggers:\n  - {{type: google, event: mail.received}}\nstages:\n"
            "  - {id: first, type: tool, tool: echo}\n"
            "  - {id: send, type: tool, tool: gmail, run_after: [first]}\n")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    calls: list[str] = []
    answer = {"gmail": '{"ok": true}'}

    async def tool_call(name, args):
        calls.append(name)
        return answer.get(name, "ok")

    store = WorkflowStore(tmp_path / "wf.db")
    svc = WorkflowService(store, lambda: vault, tool_call=tool_call)
    svc.save("g", gmail_wf("g"))
    svc.set_enabled("g", True)
    yield svc, answer, calls
    store.close()


@pytest.mark.parametrize("code,state,key", [
    ("not_connected", "blocked", "auth:google"),
    ("scope_not_granted", "blocked", "auth:google"),
    ("write_disabled", "blocked", "policy:google"),
    ("account_required", "failed", None),
])
async def test_a_connector_failure_fails_the_stage_and_names_its_block(conn, code, state, key):
    svc, answer, _ = conn
    answer["gmail"] = f'{{"ok": false, "code": "{code}", "error": "no"}}'
    await svc.deliver("d1", "g", "google.event", {"event": "mail.received"})
    await settle(svc)
    got = svc.delivery_status("d1")
    assert (got["state"], got.get("block_key"), got["error_code"]) == (state, key, code)


async def test_retry_continues_the_run_without_repeating_finished_stages(conn):
    svc, answer, calls = conn
    answer["gmail"] = '{"ok": false, "code": "not_connected", "error": "expired"}'
    first = await svc.deliver("d1", "g", "google.event", {"event": "mail.received"})
    await settle(svc)
    answer["gmail"] = '{"ok": true}'
    assert (await svc.retry_delivery("d1"))["run_id"] == first["run_id"]
    await settle(svc)
    assert svc.delivery_status("d1")["state"] == "ok" and calls == ["echo", "gmail", "gmail"]
    assert (await svc.retry_delivery("d1"))["state"] == "ok" and len(calls) == 3  # nothing to do
    assert await svc.retry_delivery("zz") is None
    svc.forget_delivery("d1")  # run from scratch
    assert svc.delivery_status("d1") is None
    await svc.deliver("d1", "g", "google.event", {"event": "mail.received"})
    await settle(svc)
    assert calls[3:] == ["echo", "gmail"] and len(svc.store.list_runs("g")) == 2


def test_only_recognised_llm_and_mcp_failures_are_blocks():
    from platform_core.workflows.blocks import connector_failure, llm_block

    class RateLimited(Exception):
        status_code = 429

    class BadRequest(Exception):
        status_code = 400

    assert llm_block(RateLimited("rate limit exceeded"))["block_key"] == "llm:provider"
    assert llm_block(BadRequest("bad request")) is None
    assert llm_block(ValueError("boom")) is None
    assert connector_failure("vault_read", '{"ok": false}') is None  # only connector tools
    assert connector_failure("gmail", "plain text") is None
