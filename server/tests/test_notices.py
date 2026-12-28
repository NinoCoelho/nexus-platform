# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Notices: the worker writes to its owner's inbox; satellites are kept in step with it."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from nexus_platform_server import notices, routes_notices
from nexus_platform_server.app import create_app
from nexus_platform_server.supervisor import WorkerSupervisor

from conftest import make_config


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform"))
    p = app.state.platform
    for email in ("a@x.com", "b@x.com"):
        p.auth.create_user(email, "pw123456", role="user", plan_id=None)
    ids = {u["email"]: str(u["id"]) for u in p.store.list_users()}
    tokens = {"tok-a": ids["a@x.com"], "tok-b": ids["b@x.com"]}
    p.supervisor.get_by_token = lambda t: SimpleNamespace(user_id=tokens[t]) if t in tokens else None
    app.state.ids = ids
    frames: list[tuple[str, str, dict]] = []

    async def send(device_id, type_, **fields):
        frames.append((device_id, type_, fields))
        return True

    p.relay_hub.user_devices_connected = lambda uid: ["mac", "linux"] if uid == ids["a@x.com"] else []
    p.relay_hub.send_to_device = send
    app.state.frames = frames
    routes_notices._hits.clear()
    return app


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _worker(tok="tok-a"):
    return {"Authorization": f"Bearer {tok}"}


def _user(app, email="a@x.com"):
    tok = app.state.platform.auth.login(email, "pw123456", user_agent="pytest")["token"]
    return {"Authorization": f"Bearer {tok}"}


def _body(key="message:1", kind="bot_message", **ref):
    return {"kind": kind, "title": "Relatório", "body": "3 contas", "dedupe_key": key,
            "ref": {"session_id": "s1", **ref}}


async def test_only_the_owner_gets_it_and_every_computer_is_told(app) -> None:
    store, ids = app.state.platform.store, app.state.ids
    async with _client(app) as c:
        assert (await c.post("/internal/notices", json=_body())).status_code == 401
        r = await c.post("/internal/notices", headers=_worker(), json=_body(
            bot={"id": "7", "name": "Fin", "handle": "fin"}, fields=[{"name": "password"}], secret="x"))
        assert r.status_code == 200, r.text
    (row,) = store.inbox_list(ids["a@x.com"])
    assert row["kind"] == "bot_message" and "secret" not in row["ref"] and "fields" not in row["ref"]
    assert store.inbox_list(ids["b@x.com"]) == []
    assert [(d, t) for d, t, _ in app.state.frames] == [("mac", "notice"), ("linux", "notice")]
    item = app.state.frames[0][2]["item"]
    assert item["ref"]["bot"]["handle"] == "fin" and "dedupe_key" not in item["ref"]
    assert "password" not in json.dumps(app.state.frames)


async def test_same_key_is_raised_once_even_after_read(app) -> None:
    store, uid = app.state.platform.store, app.state.ids["a@x.com"]
    async with _client(app) as c:
        await c.post("/internal/notices", headers=_worker(), json=_body())
        store.inbox_mark_read(uid)
        r = await c.post("/internal/notices", headers=_worker(), json=_body())
    assert r.json()["duplicate"] is True and len(store.inbox_list(uid)) == 1


async def test_opening_the_chat_reads_it_everywhere(app) -> None:
    store, uid = app.state.platform.store, app.state.ids["a@x.com"]
    async with _client(app) as c:
        await c.post("/internal/notices", headers=_worker(), json=_body("k1"))
        await c.post("/internal/notices", headers=_worker(), json={**_body("k2"), "ref": {"session_id": "s2"}})
        app.state.frames.clear()
        r = await c.post("/api/inbox/read", headers=_user(app), json={"session_id": "s1"})
        assert r.json()["marked"] == 1
        assert store.inbox_unread_count(uid) == 1
        assert [(t, f["unread"]) for _, t, f in app.state.frames] == [("notice_read", 1)] * 2
        # a chat with nothing unread changes nothing, and never means "read everything"
        assert (await c.post("/api/inbox/read", headers=_user(app), json={"session_id": "zz"})).json()["marked"] == 0
        assert store.inbox_unread_count(uid) == 1


async def test_resolve_closes_answered_and_orphaned_questions(app) -> None:
    store, uid = app.state.platform.store, app.state.ids["a@x.com"]
    async with _client(app) as c:
        for key in ("hitl:1", "hitl:2", "hitl:3", "gate:r"):
            await c.post("/internal/notices", headers=_worker(), json=_body(key, "hitl"))
        # another user's worker cannot touch them
        await c.post("/internal/notices/resolve", headers=_worker("tok-b"), json={"dedupe_key": "hitl:1"})
        assert store.inbox_unread_count(uid) == 4
        await c.post("/internal/notices/resolve", headers=_worker(), json={"dedupe_key": "hitl:1"})
        await c.post("/internal/notices/resolve", headers=_worker(), json={"prefix": "hitl:", "keep": ["hitl:2"]})
        assert (await c.post("/internal/notices/resolve", headers=_worker(), json={})).status_code == 422
    left = sorted(r["ref"]["dedupe_key"] for r in store.inbox_list(uid, unread_only=True))
    assert left == ["gate:r", "hitl:2"]
    assert any(t == "notice_resolved" for _, t, _ in app.state.frames)


async def test_reconnect_gets_unread_without_expired_approvals(app) -> None:
    store, uid = app.state.platform.store, app.state.ids["a@x.com"]
    assert notices.sync_payload(store, uid) is None
    async with _client(app) as c:
        await c.post("/internal/notices", headers=_worker(), json=_body("a", "hitl", expires_at=time.time() - 1))
        await c.post("/internal/notices", headers=_worker(), json=_body("b"))
    payload = notices.sync_payload(store, uid)
    assert payload["unread"] == 1 and [i["kind"] for i in payload["items"]] == ["bot_message"]


async def test_flood_is_refused(app, monkeypatch) -> None:
    monkeypatch.setattr(routes_notices, "RATE_MAX", 2)
    async with _client(app) as c:
        codes = [(await c.post("/internal/notices", headers=_worker(), json=_body(f"k{i}"))).status_code
                 for i in range(3)]
    assert codes == [200, 200, 429]


@pytest.mark.parametrize("flag,status,kept", [(True, "active", True), (False, "active", False),
                                              (True, "offboarded", False)])
async def test_worker_of_a_connected_computer_is_kept(app, monkeypatch, flag, status, kept) -> None:
    import dataclasses

    from nexus_platform_server import supervisor as sv

    p, uid = app.state.platform, app.state.ids["a@x.com"]
    config = dataclasses.replace(p.config, worker_idle_secs=1, keep_alive_connected_satellites=flag)
    sup = WorkerSupervisor(config, p.store, satellite_status=lambda _u: True)
    monkeypatch.setattr(sup, "_is_offboarded", lambda _u: status == "offboarded")
    evicted: list[str] = []

    async def terminate(handle):
        evicted.append(handle.user_id)

    async def cleanup(handle):
        sup._workers.pop(handle.user_id, None)

    async def not_busy(_h):
        return False

    monkeypatch.setattr(sup, "_terminate", terminate)
    monkeypatch.setattr(sup, "_cleanup", cleanup)
    monkeypatch.setattr(sv, "busy_with_turn", not_busy)
    sup._workers[uid] = SimpleNamespace(user_id=uid, last_active=time.monotonic() - 10_000,
                                        active_streams=0, proc=SimpleNamespace(poll=lambda: None, pid=1))
    await sup._sweep_once()
    assert (evicted == []) is kept
