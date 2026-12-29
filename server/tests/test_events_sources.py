# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Cron, webhooks, satellite hooks and the workers' own events through the queue."""

from __future__ import annotations

import base64
import hashlib
from types import SimpleNamespace
from typing import Any

import httpx
from fastapi import FastAPI

from nexus_platform_server.events.cron import CronProducer
from nexus_platform_server.events.hooks import satellite_forwarder
from nexus_platform_server.events.ingress import MAX_BODY, PER_MINUTE, router

from offboarding_fakes import build_world
from test_events import env  # noqa: F401 — the fixture: real worker routes and service

TOKEN = "ab" * 16


def yaml_for(wid: str, trigger: str) -> str:
    return (f"id: {wid}\ntriggers:\n  - {trigger}\nstages:\n  - {{id: s, type: tool, tool: echo}}\n")


async def collected(env: Any, seconds: float = 5) -> None:
    env.sup.alive.add("ana")
    env.sup.live = lambda: [(u, SimpleNamespace(client=env.workers[u].client, user_id=u)) for u in env.sup.alive]
    env.workers["ana"].svc.queued = True
    await env.step(seconds)


async def test_local_events_are_collected_from_a_live_worker(env) -> None:
    w = env.workers["ana"]
    w.add("v", yaml_for("v", "{type: vault, path: 'notes/*'}"))
    w.svc.emit("vault.changed", {"path": "notes/a.md"})
    await collected(env)
    await env.step(5)
    assert env.states() == [("v", "ok")] and w.calls == 1
    assert w.store.pending_events() == []
    await env.step(600)
    assert w.calls == 1
    trigger = w.store._db.execute("SELECT trigger_json FROM workflow_runs").fetchone()[0]
    assert '"notes/a.md"' in trigger and '"depth": 1' in trigger


async def test_cron_fires_from_the_gateway_and_records_what_was_missed(env) -> None:
    w = env.workers["ana"]
    w.add("c", yaml_for("c", "{type: cron, schedule: '* * * * *'}"))
    await collected(env)  # the worker declares it
    cron = CronProducer(env.store, env.users)
    env.now.t += 60
    cron.run_once()
    await env.step()
    await env.step(5)
    ran = w.calls
    assert ran >= 1 and {s for _w, s in env.states()} == {"ok"}

    env.sup.alive.clear()
    env.sup.live = lambda: []
    env.now.t += 3600  # nobody was producing
    cron.run_once()
    await env.step()
    await env.step(5)
    missed = [d for d in env.store.deliveries("ana") if d["error_code"] == "missed"]
    assert len(missed) == 1 and missed[0]["state"] == "failed"
    assert env.store.search(ids=[missed[0]["id"]])[0]["payload"]["missed"] >= 55
    assert w.calls <= ran + 2  # the recent occurrences ran, the hour of missed ones did not
    before = w.calls
    env.store.retry(ids=[missed[0]["id"]])
    await env.step()
    await env.step(5)
    assert w.calls == before + 1


async def test_nothing_is_scheduled_for_an_account_that_cannot_run(env) -> None:
    env.store.declare("ana", [{"workflow": "c", "schedule": "* * * * *", "last_at": None}], [])
    env.users.flags = "{}"
    env.now.t += 600
    CronProducer(env.store, env.users).run_once()
    assert env.store.due_events() == []


def _web(env: Any) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(router(env.store, env.users))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gateway")


def _declare_hook(env: Any, wid: str = "w") -> None:
    digest = hashlib.sha256(TOKEN.encode()).hexdigest()
    env.store.declare("ana", [], [{"workflow": wid, "token_sha256": digest}])


async def test_webhook_is_queued_and_runs(env) -> None:
    w = env.workers["ana"]
    w.add("w", yaml_for("w", "{type: webhook}"))
    env.sup.down.add("ana")
    _declare_hook(env)
    async with _web(env) as web:
        url = f"/webhook/{TOKEN}"
        for _ in range(2):  # a sender's resend carries the same id
            assert (await web.post(url, json={"n": 1}, headers={"X-GitHub-Delivery": "d1"})).status_code == 202
        env.sup.down.clear()
        await env.step()
        await env.step(5)
        assert env.states() == [("w", "ok")] and w.calls == 1
        assert (await web.post(f"/webhook/{'cd' * 16}", json={})).status_code == 404
        assert (await web.post("/webhook/nope", json={})).status_code == 404
        assert (await web.post(url, content=b"x" * (MAX_BODY + 1))).status_code == 413
        codes = [(await web.post(url, json={})).status_code for _ in range(PER_MINUTE)]
        assert codes[-1] == 429
        env.users.rows["ana"]["status"] = "disabled"
        assert (await web.post(url, json={})).status_code == 404


async def test_satellite_hook_is_accepted_with_the_worker_down(env) -> None:
    w = env.workers["ana"]
    w.add("h", yaml_for("h", "{type: hook, hook: deploy}"))
    env.sup.down.add("ana")
    forward = satellite_forwarder(env.store, env.users)
    body = {"hook": "deploy", "source": "satellite:d1", "idempotency_key": "c" * 32,
            "payload_b64": base64.b64encode(b"plain text").decode()}
    assert await forward("ana", body) == 202 and await forward("ana", body) == 202
    assert await forward("ana", {**body, "payload_b64": "!!!"}) == 422
    assert await forward("ghost", body) == 403
    env.sup.down.clear()
    await env.step()
    await env.step(5)
    assert env.states() == [("h", "ok")] and w.calls == 1


async def test_the_gateway_exposes_the_webhook_without_a_session(tmp_path) -> None:
    w = await build_world(tmp_path)
    w.platform.events.declare(w.ids["dana"], [], [
        {"workflow": "w", "token_sha256": hashlib.sha256(TOKEN.encode()).hexdigest()}])
    transport = httpx.ASGITransport(app=w.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as web:
        assert (await web.post(f"/webhook/{TOKEN}", json={"n": 1})).status_code == 202
    assert [e["source"] for e in w.platform.events.due_events()] == ["webhook"]
