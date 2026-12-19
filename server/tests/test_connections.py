# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Admin-defined connections: master-only CRUD, write-only secrets, per-group grants,
the worker overlay and the personal-MCP guard on the proxy."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from conftest import make_config
from nexus_platform_server import connections as C
from nexus_platform_server.app import create_app
from nexus_platform_server.proxy import _personal_mcp_blocked
from nexus_platform_server.spawn_env import entitled_connection_overlay

SECRET = "ghp_supersecret_value"
MCP = {"transport": "streamable-http", "url": "https://mcp.example.com/mcp",
       "headers": {"Authorization": f"Bearer {SECRET}", "X-Team": "ops"}}


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform"))
    p = app.state.platform
    p.store.create_plan("ops", "Ops", None, 25, 0, 20, "pool", json.dumps({}))
    p.store.create_plan("dev", "Dev", None, 25, 0, 20, "pool", json.dumps({"can_personal_mcp": True}))
    p.auth.create_user("a@x.com", "pw123456", role="master", plan_id=None)
    p.auth.create_user("o@x.com", "pw123456", role="user", plan_id="ops")
    p.auth.create_user("d@x.com", "pw123456", role="user", plan_id="dev")
    return app


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _h(app, email: str) -> dict:
    tok = app.state.platform.auth.login(email, "pw123456", user_agent="pytest")["token"]
    return {"Authorization": f"Bearer {tok}"}


async def _create(c, app, name="gh", cfg=None) -> str:
    r = await c.put("/admin/connections", json={"name": name, "type": "mcp", "config": cfg or MCP},
                    headers=_h(app, "a@x.com"))
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def test_master_only(app) -> None:
    async with _client(app) as c:
        for method, url in (("GET", "/admin/connections"),):
            assert (await c.request(method, url, headers=_h(app, "o@x.com"))).status_code == 403
        r = await c.put("/admin/connections", json={"name": "x", "type": "mcp", "config": MCP},
                        headers=_h(app, "o@x.com"))
        assert r.status_code == 403


async def test_secret_is_write_only_and_mask_keeps_it(app) -> None:
    async with _client(app) as c:
        cid = await _create(c, app)
        listed = (await c.get("/admin/connections", headers=_h(app, "a@x.com"))).json()
        assert SECRET not in json.dumps(listed)
        cfg = listed[0]["config"]
        assert cfg["headers"]["Authorization"] == C.MASK and cfg["headers"]["X-Team"] == "ops"
        assert listed[0]["has_secrets"] is True
        # edit another field, send the masked value back: the stored secret survives
        cfg["headers"]["X-Team"] = "platform"
        r = await c.put("/admin/connections", json={"name": "gh", "type": "mcp", "config": cfg},
                        headers=_h(app, "a@x.com"))
        assert r.status_code == 200 and r.json()["id"] == cid
        await c.put(f"/admin/connections/{cid}/access", json={"groups": ["ops"]}, headers=_h(app, "a@x.com"))
        p = app.state.platform
        overlay = entitled_connection_overlay(p.config if hasattr(p, "config") else p.supervisor._config,
                                              p.store, p.store.list_users()[1]["id"])
        assert overlay["gh"]["headers"]["Authorization"] == f"Bearer {SECRET}"
        assert overlay["gh"]["headers"]["X-Team"] == "platform"
        assert overlay["gh"]["type"] == "mcp"


async def test_validation(app) -> None:
    async with _client(app) as c:
        h = _h(app, "a@x.com")
        bad = [
            {"name": "a__b", "type": "mcp", "config": MCP},
            {"name": "s", "type": "mcp", "config": {"transport": "stdio", "command": []}},
            {"name": "s", "type": "mcp", "config": {"transport": "sse", "url": "ftp://x"}},
            {"name": "s", "type": "nope", "config": {}},
        ]
        for body in bad:
            assert (await c.put("/admin/connections", json=body, headers=h)).status_code == 422, body


async def test_access_enable_and_delete(app) -> None:
    p = app.state.platform
    cfg = p.supervisor._config
    users = {u["email"]: u for u in p.store.list_users()}
    async with _client(app) as c:
        h = _h(app, "a@x.com")
        cid = await _create(c, app)
        assert entitled_connection_overlay(cfg, p.store, users["o@x.com"]["id"]) == {}  # no grant yet
        await c.put(f"/admin/connections/{cid}/access", json={"groups": ["ops"]}, headers=h)
        assert "gh" in entitled_connection_overlay(cfg, p.store, users["o@x.com"]["id"])
        assert entitled_connection_overlay(cfg, p.store, users["d@x.com"]["id"]) == {}
        mine = (await c.get("/api/connections", headers=_h(app, "o@x.com"))).json()
        assert mine == [{"name": "gh", "type": "mcp"}]
        await c.put(f"/admin/connections/{cid}/access", json={"groups": ["*"]}, headers=h)
        assert "gh" in entitled_connection_overlay(cfg, p.store, users["d@x.com"]["id"])
        await c.patch(f"/admin/connections/{cid}/enabled", json={"enabled": False}, headers=h)
        assert entitled_connection_overlay(cfg, p.store, users["o@x.com"]["id"]) == {}
        assert (await c.delete(f"/admin/connections/{cid}", headers=h)).status_code == 204
        assert (await c.delete(f"/admin/connections/{cid}", headers=h)).status_code == 404


def test_personal_mcp_guard(app) -> None:
    from nexus_platform_server.auth import Principal

    p = app.state.platform
    users = {u["email"]: u for u in p.store.list_users()}

    def pr(email: str) -> Principal:
        u = users[email]
        return Principal(user_id=u["id"], role=u["role"], session_id="s")

    assert _personal_mcp_blocked(p, pr("o@x.com"), "PUT", "mcp/config/x", b"{}") is True
    assert _personal_mcp_blocked(p, pr("o@x.com"), "POST", "mcp/test", b"{}") is True
    assert _personal_mcp_blocked(p, pr("o@x.com"), "PATCH", "config", b'{"mcp": {}}') is True
    assert _personal_mcp_blocked(p, pr("o@x.com"), "PATCH", "config", b'{"agent": {}}') is False
    assert _personal_mcp_blocked(p, pr("o@x.com"), "GET", "mcp/servers", b"") is False
    assert _personal_mcp_blocked(p, pr("d@x.com"), "PUT", "mcp/config/x", b"{}") is False  # can_personal_mcp
    assert _personal_mcp_blocked(p, pr("a@x.com"), "PUT", "mcp/config/x", b"{}") is False  # master


API = {"spec": json.dumps({"openapi": "3.0.0", "servers": [{"url": "https://a.example/v1"}],
                           "paths": {"/x": {"get": {"operationId": "getX"}, "post": {"operationId": "makeX"}}}}),
       "auth": {"type": "bearer"}, "auth_params": {"token": SECRET}}


async def test_api_connection_secrets_and_inspect(app) -> None:
    async with _client(app) as c:
        h = _h(app, "a@x.com")
        r = await c.put("/admin/connections", json={"name": "svc", "type": "api", "config": API}, headers=h)
        assert r.status_code == 200, r.text
        listed = (await c.get("/admin/connections", headers=h)).json()
        assert SECRET not in json.dumps(listed)
        assert listed[0]["config"]["auth_params"]["token"] == C.MASK
        ins = await c.post("/admin/connections/inspect-api", json={"spec": API["spec"]}, headers=h)
        assert ins.status_code == 200
        assert ins.json()["base_url"] == "https://a.example/v1"
        assert {(o["id"], o["read_only"]) for o in ins.json()["operations"]} == {("getX", True), ("makeX", False)}
        bad = await c.post("/admin/connections/inspect-api", json={"spec": "{}"}, headers=h)
        assert bad.status_code == 422
        for cfg in ({"auth": {"type": "bearer"}}, {**API, "auth": {"type": "magic"}}, {**API, "base_url": "ftp://x"}):
            assert (await c.put("/admin/connections", json={"name": "b", "type": "api", "config": cfg}, headers=h)).status_code == 422
        denied = await c.post("/admin/connections/inspect-api", json={"spec": API["spec"]}, headers=_h(app, "o@x.com"))
        assert denied.status_code == 403
