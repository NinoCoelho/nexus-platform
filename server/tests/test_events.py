# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Event queue: producer, store and dispatcher against the REAL worker routes and
workflow service (in process); only the supervisor and the user table are fakes."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from nexus_platform_server.events.dispatcher import Dispatcher
from nexus_platform_server.events.producer import producer
from nexus_platform_server.events.store import EventStore
from platform_core.server.routes.event_deliveries import router
from platform_core.workflows import WorkflowStore
from platform_core.workflows.service import MAX_RUNS_PER_MINUTE, WorkflowService


class Users:
    def __init__(self) -> None:
        self.rows = {u: {"id": u, "status": "active", "role": "user", "plan_id": "p"} for u in ("ana", "bob")}
        self.flags = '{"can_workflows": true}'

    def get_user(self, uid: str) -> dict[str, Any] | None:
        return self.rows.get(uid)

    def get_plan(self, _pid: str) -> dict[str, Any]:
        return {"flags_json": self.flags}


class Worker:
    def __init__(self, root: Path, name: str) -> None:
        self.vault = root / name
        self.vault.mkdir()
        self.fail = False
        self.calls = 0
        self.hold: asyncio.Event | None = None

        async def tool_call(_name: str, _args: dict) -> str:
            self.calls += 1
            if self.hold is not None:
                await self.hold.wait()
            if self.fail:
                raise ValueError("boom")
            return "ok"

        self.store = WorkflowStore(root / f"{name}.db")
        self.tool_call = tool_call
        self.boot()

    def boot(self) -> None:
        """A (re)started worker: same database, no task in memory."""
        self.svc = WorkflowService(self.store, lambda: self.vault, tool_call=self.tool_call)
        app = FastAPI()
        app.include_router(router)
        app.state.workflow_service = self.svc
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://worker")

    def add(self, wid: str, yaml: str = "") -> None:
        # written straight to this worker's vault: vault.write_file follows a process-wide env var
        path = self.vault / "workflows" / f"{wid}.yaml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml or (f"id: {wid}\ntriggers:\n  - {{type: m365, event: mail.received}}\n"
                                 "stages:\n  - {id: s, type: tool, tool: echo}\n"))
        self.svc.set_enabled(wid, True)

    async def settle(self) -> None:
        while self.svc._tasks:
            await asyncio.gather(*list(self.svc._tasks.values()))


class Supervisor:
    def __init__(self, workers: dict[str, Worker]) -> None:
        self.workers = workers
        self.down: set[str] = set()
        self.alive: set[str] = set()
        self.touched: list[str] = []

    async def ensure(self, uid: str) -> Any:
        if uid in self.down:
            raise RuntimeError("cannot spawn")
        self.alive.add(uid)
        return SimpleNamespace(client=self.workers[uid].client, user_id=uid)

    def running(self, uid: str) -> bool:
        return uid in self.alive

    def touch(self, handle: Any) -> None:
        self.touched.append(handle.user_id)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("NEXUS_VAULT_DIR", raising=False)
    now = SimpleNamespace(t=1_000_000.0)
    store = EventStore(tmp_path / "events.db", clock=lambda: now.t)
    users, workers = Users(), {u: Worker(tmp_path, u) for u in ("ana", "bob")}
    sup = Supervisor(workers)
    disp = Dispatcher(store, users, sup, paused=lambda: False)
    put = producer(store, "m365")

    async def mail(uid: str = "ana", mid: str = "m1") -> int:
        return await put(uid, {"event": "mail.received", "idempotency_key": mid, "payload": {"id": mid}})

    async def step(seconds: float = 0) -> None:
        now.t += seconds
        await disp.run_once()
        for w in workers.values():
            await w.settle() if w.hold is None else await asyncio.sleep(0)

    states = lambda uid="ana": [(d["workflow_id"], d["state"]) for d in store.deliveries(uid)]  # noqa: E731
    yield SimpleNamespace(store=store, users=users, workers=workers, sup=sup, disp=disp, mail=mail,
                          step=step, states=states, now=now)
    for w in workers.values():
        w.store.close()


async def test_an_event_is_queued_once_and_followed_to_the_end(env) -> None:
    w = env.workers["ana"]
    w.add("a")
    w.add("b")
    assert await env.mail() == 202 and await env.mail() == 202  # resent by the poller
    await env.step()
    assert env.states() == [("a", "running"), ("b", "running")] and env.sup.touched
    await env.step(5)
    assert env.states() == [("a", "ok"), ("b", "ok")] and w.calls == 2
    await env.step(600)
    assert w.calls == 2


async def test_the_producer_keeps_queueing_while_workers_are_down(env) -> None:
    env.workers["ana"].add("a")
    env.sup.down.add("ana")
    for n in range(3):
        assert await env.mail(mid=f"m{n}") == 202
    await env.step()
    assert env.states() == []  # not matched yet: only the worker knows the workflows
    env.sup.down.clear()
    await env.step(600)
    await env.step(5)
    assert env.states() == [("a", "ok")] * 3 and env.workers["ana"].calls == 3


async def test_over_the_rate_limit_waits_and_then_runs(env) -> None:
    w = env.workers["ana"]
    w.add("a")
    for n in range(MAX_RUNS_PER_MINUTE + 5):
        await env.mail(mid=f"m{n}")
    await env.step()
    blocked = [d for d in env.store.deliveries("ana") if d["state"] == "blocked"]
    assert len(blocked) == 5 and {d["block_key"] for d in blocked} == {"rate:a"}
    w.store._db.execute("UPDATE workflow_runs SET created_at='2000-01-01T00:00:00Z'")
    w.store._db.commit()
    await env.step(30)
    await env.step(5)
    assert [s for _w, s in env.states()] == ["ok"] * (MAX_RUNS_PER_MINUTE + 5)
    assert w.calls == MAX_RUNS_PER_MINUTE + 5
    assert all(d["block_key"] is None for d in env.store.deliveries("ana"))


async def test_failure_is_kept_with_its_error_and_not_retried(env) -> None:
    w = env.workers["ana"]
    w.add("a")
    w.fail = True
    await env.mail()
    await env.step()
    await env.step(5)
    d = env.store.deliveries("ana")[0]
    assert d["state"] == "failed" and d["error_code"] == "ValueError" and "boom" in d["error"]
    await env.step(3600)
    assert w.calls == 1


async def test_a_workflow_disabled_meanwhile_blocks_until_enabled(env) -> None:
    w = env.workers["ana"]
    w.add("a")
    env.users.flags = "{}"
    await env.mail()
    await env.step()
    assert env.states() == [] and w.calls == 0  # group without workflows: nothing is matched
    env.users.flags = '{"can_workflows": true}'
    original = w.svc.match_event

    def match_then_disable(*a: Any) -> list[str]:
        found = original(*a)
        w.svc.set_enabled("a", False)
        return found

    w.svc.match_event = match_then_disable  # type: ignore[method-assign]
    await env.step(600)
    d = env.store.deliveries("ana")[0]
    assert d["state"] == "blocked" and d["block_key"] == "workflow:a"
    w.svc.set_enabled("a", True)
    await env.step(3600)
    await env.step(5)
    assert env.states() == [("a", "ok")]


async def test_a_worker_restart_mid_run_is_reported_not_rerun(env) -> None:
    w = env.workers["ana"]
    w.add("a")
    w.hold = asyncio.Event()
    await env.mail()
    await env.step()
    old = list(w.svc._tasks.values())
    w.boot()
    await env.step(5)
    d = env.store.deliveries("ana")[0]
    assert d["state"] == "failed" and d["error_code"] == "interrupted"
    for t in old:
        t.cancel()


async def test_a_gate_waits_without_waking_the_worker(env) -> None:
    w = env.workers["ana"]
    w.add("a", "id: a\ntriggers:\n  - {type: m365, event: mail.received}\nstages:\n"
               "  - {id: g, type: gate, prompt: 'ok?'}\n")
    await env.mail()
    await env.step()
    await env.step(5)
    assert env.states() == [("a", "waiting")]
    env.sup.alive.clear()  # evicted
    await env.step(3600)
    assert not env.sup.alive
    env.sup.alive.add("ana")
    await w.svc.resume(env.store.deliveries("ana")[0]["run_id"], {"ok": True}, wait=True)
    await env.step(3600)
    assert env.states() == [("a", "ok")]


async def test_users_are_isolated_held_and_erased(env) -> None:
    for u in ("ana", "bob"):
        env.workers[u].add("a")
    env.users.rows["bob"]["status"] = "disabled"
    await env.mail("ana")
    await env.mail("bob")
    await env.step()
    await env.step(5)
    assert env.states("ana") == [("a", "ok")] and env.states("bob") == [] and env.workers["bob"].calls == 0
    env.users.rows["bob"]["status"] = "active"
    await env.step(600)
    await env.step(5)
    assert env.states("bob") == [("a", "ok")]
    env.users.rows["bob"]["status"] = "offboarded"
    await env.mail("bob", "m2")
    await env.step()
    assert env.states("bob") == [] and env.store.due_events() == []
    assert env.states("ana") == [("a", "ok")]


async def test_oversized_payload_and_pruning(env) -> None:
    put = producer(env.store, "m365")
    assert await put("ana", {"event": "mail.received", "idempotency_key": "big",
                             "payload": {"v": "x" * 20000}}) == 413
    env.workers["ana"].add("a")
    await env.mail()
    await env.step()
    await env.step(5)
    env.now.t += 31 * 86400
    env.store.prune()
    assert env.states() == [] and env.store._read("SELECT * FROM events") == []
    assert env.store.path.stat().st_mode & 0o777 == 0o600


# -- blocks, probe, release, operator actions ------------------------------------


def gmail_like(w: Worker, wid: str = "a") -> dict[str, str]:
    """A workflow whose only step is a connector call whose answer the test controls."""
    answer = {"v": '{"ok": false, "code": "not_connected", "error": "expired"}'}

    async def tool_call(_name: str, _args: dict) -> str:
        w.calls += 1
        return answer["v"]

    w.tool_call = tool_call
    w.boot()
    w.add(wid, f"id: {wid}\ntriggers:\n  - {{type: m365, event: mail.received}}\n"
               "stages:\n  - {id: s, type: tool, tool: m365_mail}\n")
    return answer


async def blocked_three(env) -> tuple[Worker, dict[str, str]]:
    w = env.workers["ana"]
    answer = gmail_like(w)
    for n in range(3):
        await env.mail(mid=f"m{n}")
    await env.step()
    await env.step(5)
    assert [s for _w, s in env.states()] == ["blocked"] * 3 and w.calls == 3
    assert {d["block_key"] for d in env.store.deliveries("ana")} == {"auth:m365"}
    return w, answer


async def test_a_block_is_probed_with_one_and_releases_the_group(env) -> None:
    w, answer = await blocked_three(env)
    await env.step(3600)  # still broken: one probe, not three
    await env.step(5)
    assert w.calls == 4 and [s for _w, s in env.states()] == ["blocked"] * 3
    answer["v"] = '{"ok": true}'
    for seconds in (3600, 5, 5, 5):
        await env.step(seconds)
    assert [s for _w, s in env.states()] == ["ok"] * 3 and w.calls == 7
    assert len(w.store.list_runs("a")) == 3  # resumed, not started again


async def test_a_signal_releases_without_waiting_for_the_backoff(env) -> None:
    w, answer = await blocked_three(env)
    answer["v"] = '{"ok": true}'
    env.store.release("auth:google", "ana")
    env.store.release("auth:m365", "bob")
    await env.step(1)
    assert w.calls == 3  # neither signal is about these
    env.store.release("auth:m365", "ana")
    for _ in range(4):
        await env.step(3)
    assert [s for _w, s in env.states()] == ["ok"] * 3


async def test_retry_and_discard_one_some_or_all(env) -> None:
    w = env.workers["ana"]
    w.add("a")
    w.fail = True
    for n in range(3):
        await env.mail(mid=f"m{n}")
    await env.step()
    await env.step(5)
    first, second, third = [d["id"] for d in env.store.deliveries("ana")]
    assert env.store.counts("ana")["states"] == {"failed": 3}
    assert env.store.retry(user_id="bob", ids=[first]) == 0  # someone else's
    assert env.store.discard(user_id="ana", ids=[third]) == 1
    w.fail = False
    assert env.store.retry(user_id="ana", ids=[first]) == 1
    await env.step()
    await env.step(5)
    assert [d["state"] for d in env.store.search(user_id="ana", state="ok")] == ["ok"]
    assert env.store.retry(user_id="ana", workflow_id="a", state="failed") == 1
    await env.step()
    await env.step(5)
    assert env.store.counts("ana")["states"] == {"ok": 2, "discarded": 1}
    assert len(w.store.list_runs("a")) == 3 and w.calls == 5
    assert env.store.retry(user_id="ana", ids=[second]) == 0  # finished: only "from scratch"
    assert env.store.retry(user_id="ana", ids=[second], fresh=True) == 1
    await env.step()
    await env.step(5)
    assert len(w.store.list_runs("a")) == 4 and w.calls == 6


async def test_bulk_retry_is_paced(env) -> None:
    w = env.workers["ana"]
    w.add("a")
    w.fail = True
    for n in range(25):
        await env.mail(mid=f"m{n}")
    await env.step()
    w.store._db.execute("UPDATE workflow_runs SET created_at='2000-01-01T00:00:00Z'")
    for seconds in (30, 5, 5):
        await env.step(seconds)
    assert env.store.counts("ana")["states"] == {"failed": 25}
    w.fail, w.calls = False, 0
    assert env.store.retry(user_id="ana") == 25
    await env.step()
    assert w.calls == 1
    for _ in range(80):  # one after another, and at most 20 a minute
        await env.step(5)
    assert w.calls == 25 and env.store.counts("ana")["states"] == {"ok": 25}


async def test_retries_run_one_at_a_time_and_new_events_do_not_wait(env) -> None:
    w = env.workers["ana"]
    w.add("a")
    w.fail = True
    for n in range(3):
        await env.mail(mid=f"m{n}")
    await env.step()
    await env.step(5)
    assert env.store.counts("ana")["states"] == {"failed": 3}

    w.fail, w.calls, w.hold = False, 0, asyncio.Event()
    assert env.store.retry(user_id="ana") == 3
    for _ in range(3):
        await env.step(5)
    assert w.calls == 1
    assert env.store.counts("ana")["states"] == {"running": 1, "pending": 2}

    await env.mail(mid="new")
    await env.step(5)
    assert w.calls == 2  # the new event started beside the retry
    assert env.store.counts("ana")["states"] == {"running": 2, "pending": 2}

    w.hold.set()
    w.hold = None
    await w.settle()
    for _ in range(6):
        await env.step(5)
    assert env.store.counts("ana")["states"] == {"ok": 4} and w.calls == 4


async def test_automatic_retries_are_limited(env) -> None:
    w = env.workers["ana"]
    w.add("a")
    w.add("b")
    w.fail = True
    await env.mail()
    await env.step()
    await env.step(5)
    ids = [d["id"] for d in env.store.deliveries("ana")]
    assert len(ids) == 2

    seen = env.store.affected("retry", auto=True, caller_workflow="b", user_id="ana")
    assert [r["workflow_id"] for r in seen] == ["a"]
    assert env.store.counts("ana")["states"] == {"failed": 2}  # looking changes nothing

    for _ in range(2):
        assert env.store.retry(user_id="ana", ids=ids, auto=True, caller_workflow="b") == 1
        for _ in range(4):
            await env.step(5)
        assert env.store.counts("ana")["states"] == {"failed": 2}
    assert env.store.retry(user_id="ana", ids=ids, auto=True, caller_workflow="b") == 0  # a third time
    assert env.store.retry(user_id="ana", ids=ids, auto=True) == 1  # "b", which never had one
    env.store.discard(user_id="ana")
    assert env.store.retry(user_id="ana", ids=ids, auto=True) == 0  # discarded stays discarded
    assert env.store.retry(user_id="ana", ids=ids) == 2  # a person is not limited


def test_filter_by_error_code(env) -> None:
    env.store.put("m365", "ana", "mail.received", {"id": "1"}, "1")
    eid = env.store.due_events()[0]["id"]
    env.store.set_matched(eid, "ana", ["a", "b"], missed=True)
    assert env.store.retry(user_id="ana", error_code="truncated") == 0
    assert len(env.store.affected("retry", user_id="ana", error_code="missed")) == 2


def test_a_queue_from_before_gains_the_retried_column(tmp_path) -> None:
    path = tmp_path / "events.db"
    EventStore(path)
    with sqlite3.connect(path) as c:
        c.execute("ALTER TABLE deliveries DROP COLUMN retried")
        c.execute("ALTER TABLE deliveries DROP COLUMN auto_retries")
    EventStore(path)
    with sqlite3.connect(path) as c:
        assert {"retried", "auto_retries"} <= {r[1] for r in c.execute("PRAGMA table_info(deliveries)")}


# -- HTTP: owner and admin views, signals ----------------------------------------


async def test_owner_sees_and_retries_only_their_own_admin_sees_no_content(tmp_path) -> None:
    from enterprise_fakes import client, make_app, make_user, bootstrap_master

    app = make_app(tmp_path)
    master = await bootstrap_master(app)
    ana = await make_user(app, master, "ana@corp.com")
    bob = await make_user(app, master, "bob@corp.com")
    events: EventStore = app.state.platform.events
    uid = app.state.platform.store.get_user_by_email("ana@corp.com")["id"]
    events.put("m365", uid, "mail.received", {"id": "m1", "subject": "SECRET SUBJECT"}, "k1")
    events.set_matched(events.due_events()[0]["id"], uid, ["wf"])
    did = events.deliveries(uid)[0]["id"]
    events.update(did, state="blocked", block_key="policy:m365", error_code="write_disabled",
                  error="SECRET ERROR", delay_s=3600)

    async with client(app, ana) as a:
        got = (await a.get("/api/event-queue")).json()
        assert got["items"][0]["title"] == "SECRET SUBJECT" and got["items"][0]["error"] == "SECRET ERROR"
        assert got["states"] == {"blocked": 1} and got["blocks"] == [{"block_key": "policy:m365", "count": 1}]
        assert (await a.get("/api/event-queue?state=nope")).status_code == 422
        assert (await a.get("/admin/event-queue")).status_code == 403
    async with client(app, bob) as b:
        assert (await b.get("/api/event-queue")).json()["items"] == []
        assert (await b.post("/api/event-queue/retry", json={"ids": [did]})).json() == {"count": 0}
        assert (await b.post("/api/event-queue/discard", json={})).json() == {"count": 0}
    async with client(app) as anon:
        assert (await anon.get("/api/event-queue")).status_code == 401
    async with client(app, master) as m:
        r = await m.get("/admin/event-queue")
        assert r.json()["items"][0]["email"] == "ana@corp.com" and "SECRET" not in r.text
        # an admin change lifts policy blocks
        assert events.due_deliveries(("blocked",)) == []
        plan = (await m.post("/admin/plans", json={"id": "x", "name": "X"})).status_code
        assert plan < 300 and [d["id"] for d in events.due_deliveries(("blocked",))] == [did]
    async with client(app, ana) as a:
        assert (await a.post("/api/event-queue/discard", json={"ids": [did]})).json() == {"count": 1}
        assert (await a.post("/api/event-queue/retry", json={})).json() == {"count": 1}
