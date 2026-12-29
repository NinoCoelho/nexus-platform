# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Event queue: producer, store and dispatcher against the REAL worker routes and
workflow service (in process); only the supervisor and the user table are fakes."""

from __future__ import annotations

import asyncio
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
