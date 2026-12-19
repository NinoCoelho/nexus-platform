# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Extensão Chrome remota: fila de comandos do page tool, escopo por usuário."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.ext_hub import ExtensionHub
from nexus_platform_server.routes_extension import server_page


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform", bridge_tools=["page"]))
    p = app.state.platform
    p.auth.create_user("a@x.com", "pw123456", role="master", plan_id=None)
    p.auth.create_user("b@x.com", "pw123456", role="user", plan_id=None)
    return app


def _login(app, email: str) -> dict:
    return app.state.platform.auth.login(email, "pw123456", user_agent="pytest")


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _h(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


async def test_requires_auth(app):
    async with _client(app) as c:
        assert (await c.get("/ext/commands?wait=0")).status_code == 401
        assert (await c.post("/ext/results", json={"id": "x"})).status_code == 401
        assert (await c.get("/ext/ping")).status_code == 401
        assert (await c.post("/ext/refresh")).status_code == 401


async def test_offline_without_poll(app):
    uid = _login(app, "a@x.com")["user"]["id"]
    resp = await server_page(app.state.platform.ext_hub, uid, {"action": "read"}, 1000)
    assert resp.status_code == 409
    assert json.loads(resp.body)["error"]["code"] == "extension_offline"


async def test_roundtrip_command_and_result(app):
    a = _login(app, "a@x.com")
    hub = app.state.platform.ext_hub
    async with _client(app) as c:
        ping = await c.get("/ext/ping?client=p1", headers=_h(a["token"]))
        assert ping.json()["page_tool"] is True
        task = asyncio.create_task(
            server_page(hub, a["user"]["id"], {"action": "click", "text": "Enviar"}, 5000)
        )
        got = (await c.get("/ext/commands?wait=5&client=p1", headers=_h(a["token"]))).json()
        assert len(got["commands"]) == 1
        cmd = got["commands"][0]
        assert cmd["args"]["action"] == "click" and cmd["mutable"] is True
        r = await c.post(
            "/ext/results",
            json={"id": cmd["id"], "ok": True, "result": {"clicked": True}},
            headers=_h(a["token"]),
        )
        assert r.status_code == 200
        out = json.loads((await task).body)
        assert out == {"ok": True, "result": {"clicked": True}}
        # resultado repetido/expirado
        again = await c.post("/ext/results", json={"id": cmd["id"], "ok": True}, headers=_h(a["token"]))
        assert again.status_code == 404


async def test_read_is_not_mutable_and_unsupported_rejected(app):
    a = _login(app, "a@x.com")
    hub = app.state.platform.ext_hub
    uid = a["user"]["id"]
    hub.touch(uid, "p")
    task = asyncio.create_task(server_page(hub, uid, {"action": "read"}, 5000))
    batch = await hub.poll(uid, "p", 2)
    assert batch[0]["mutable"] is False
    hub.submit(uid, batch[0]["id"], {"ok": False, "error": {"code": "user_denied", "message": "n"}})
    out = json.loads((await task).body)
    assert out["ok"] is False and out["error"]["code"] == "user_denied"
    bad = await server_page(hub, uid, {"action": "replay"}, 1000)
    assert bad.status_code == 400


async def test_user_isolation(app):
    a, b = _login(app, "a@x.com"), _login(app, "b@x.com")
    hub = app.state.platform.ext_hub
    hub.touch(a["user"]["id"], "p")
    assert not hub.connected(b["user"]["id"])  # presença de a não vaza para b
    resp = await server_page(hub, b["user"]["id"], {"action": "read"}, 500)
    assert resp.status_code == 409
    task = asyncio.create_task(server_page(hub, a["user"]["id"], {"action": "read"}, 600))
    await asyncio.sleep(0.05)
    async with _client(app) as c:
        # b não enxerga o comando de a
        other = (await c.get("/ext/commands?wait=0", headers=_h(b["token"]))).json()
        assert other["commands"] == []
        mine = (await c.get("/ext/commands?wait=0", headers=_h(a["token"]))).json()["commands"]
        assert len(mine) == 1
        # b não resolve o comando de a
        r = await c.post("/ext/results", json={"id": mine[0]["id"], "ok": True}, headers=_h(b["token"]))
        assert r.status_code == 404
    assert json.loads((await task).body)["error"]["code"] == "timeout"


async def test_refresh_issues_new_valid_token(app):
    a = _login(app, "a@x.com")
    async with _client(app) as c:
        r = await c.post("/ext/refresh", headers=_h(a["token"]))
        assert r.status_code == 200
        new = r.json()["token"]
        assert new != a["token"]
        assert (await c.get("/ext/ping", headers=_h(new))).status_code == 200


async def test_queue_cap_and_timeout_cleanup():
    hub = ExtensionHub()
    hub.touch("u", "p")
    tasks = [asyncio.create_task(hub.dispatch("u", {"action": "read"}, 1000)) for _ in range(16)]
    await asyncio.sleep(0.05)
    from nexus_platform_server.ext_hub import ExtBusy

    with pytest.raises(ExtBusy):
        await hub.dispatch("u", {"action": "read"}, 1000)
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert hub._queues["u"] == [] and not hub._pending


async def test_download_chrome(app, tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    monkeypatch.setenv("NEXUS_PLATFORM_CHROME_DIST", str(dist))
    async with _client(app) as c:
        assert (await c.get("/downloads/chrome")).status_code == 404
        (dist / "nexus-chrome-0.9.0.zip").write_bytes(b"old")
        (dist / "nexus-chrome-0.10.0.zip").write_bytes(b"newer")
        r = await c.get("/downloads/chrome")
        assert r.status_code == 200 and r.content == b"newer"


def test_cors_only_for_listed_origins(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_PLATFORM_EXT_ORIGINS", "chrome-extension://abc,*")
    app = create_app(make_config(tmp_path / "p2"))
    import asyncio as _a

    async def go():
        async with _client(app) as c:
            ok = await c.options("/auth/login", headers={
                "Origin": "chrome-extension://abc", "Access-Control-Request-Method": "POST"})
            bad = await c.options("/auth/login", headers={
                "Origin": "chrome-extension://evil", "Access-Control-Request-Method": "POST"})
            return ok, bad

    ok, bad = _a.run(go())
    assert ok.headers.get("access-control-allow-origin") == "chrome-extension://abc"
    assert "access-control-allow-origin" not in bad.headers
