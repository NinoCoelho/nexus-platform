from __future__ import annotations

import json
from pathlib import Path

import pytest

from platform_core import vault
from platform_core.agent import mode_policy as mp
from platform_core.dashboards.service import DashboardService
from platform_core.tools.dashboard_publish_tool import (
    DASHBOARD_PUBLISH_MANAGE_TOOL,
    handle_dashboard_publish_manage_tool,
)
from platform_core.workflows.connectors import _group_of


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    monkeypatch.setattr(vault, "write_file", lambda rel, text: _w(root, rel, text), raising=True)
    flag = {"on": True}
    svc = DashboardService(lambda: root, allowed=lambda: flag["on"])
    return svc, flag, root


def _w(root: Path, rel: str, text: str):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return {"ok": True}


class FakePub:
    def __init__(self, svc):
        self.svc = svc

    async def publish(self, did):
        d = self.svc.get(did)
        return {"slug": d.slug, "updated_at": d.updated_at}

    async def unpublish(self, did):
        return self.svc.set_access(did, {"mode": "private"})


async def call(env, **args):
    svc = env[0]
    pub = FakePub(svc)
    return json.loads(await handle_dashboard_publish_manage_tool(args, lambda: svc, lambda: pub))


async def test_lifecycle(env):
    r = await call(env, action="create", title="Vendas")
    assert r["ok"] and r["url"] == f"/d/{r['slug']}"
    did, slug = r["id"], r["slug"]
    r = await call(env, action="add_widget", id=did, widget={"type": "text", "config": {"text": "oi"}})
    assert r["ok"]
    wid = r["widget_id"]
    r = await call(env, action="set_data", id=did, widget_id=wid, data="novo")
    assert r["ok"]
    r = await call(env, action="get", id=did)
    assert r["slug"] == slug and r["url"] == f"/d/{slug}" and r["updated_at"]
    assert r["widgets"][0]["data"]["text"] == "novo"
    assert (await call(env, action="preview", id=did))["widgets"][0]["id"] == wid
    assert (await call(env, action="set_access", id=did, access={"mode": "public"}))["access"] == "public"
    r = await call(env, action="publish", id=did)
    assert r["ok"] and r["url"] == f"/d/{slug}"
    assert (await call(env, action="unpublish", id=did))["access"] == "private"
    r = await call(env, action="update_widget", id=did, widget_id=wid, patch={"w": 6})
    assert r["ok"]
    assert (await call(env, action="remove_widget", id=did, widget_id=wid))["widgets"] == 0
    assert [d["id"] for d in (await call(env, action="list"))["dashboards"]] == [did]


async def test_flag_off(env):
    env[1]["on"] = False
    r = await call(env, action="list")
    assert not r["ok"] and "can_dashboards" in r["error"]


async def test_regenerate_requires_confirm(env):
    did = (await call(env, action="create", title="X"))["id"]
    old = env[0].get(did).slug
    r = await call(env, action="regenerate_slug", id=did)
    assert not r["ok"] and "confirm" in r["error"]
    assert env[0].get(did).slug == old
    r = await call(env, action="regenerate_slug", id=did, confirm=True)
    assert r["ok"] and r["slug"] != old and r["old_url"] == f"/d/{old}"


async def test_errors_and_unavailable(env):
    assert not (await call(env, action="get", id="nope"))["ok"]
    assert not (await call(env, action="bogus"))["ok"]
    out = json.loads(await handle_dashboard_publish_manage_tool({"action": "list"}, None))
    assert not out["ok"]


def test_mode_policy_and_schema():
    name = DASHBOARD_PUBLISH_MANAGE_TOOL.name
    assert name == "dashboard_publish_manage"
    acts = set(DASHBOARD_PUBLISH_MANAGE_TOOL.parameters["properties"]["action"]["enum"])
    assert acts == mp.READ_ONLY[name] | mp.MUTATING[name]
    assert mp.READ_ONLY[name] == {"list", "get", "preview"}
    assert {"publish", "set_data", "regenerate_slug"} <= mp.MUTATING[name]
    assert "dashboard_publish_manage" not in __import__(
        "platform_core.workflows.service", fromlist=["DENIED_TOOLS"]).DENIED_TOOLS
    assert _group_of(name)[0] == "dashboard"


async def test_tool_widget_title_add_and_update(env):
    from platform_core.dashboards.snapshot import build_snapshot
    svc = env[0]
    r = await call(env, action="create", title="P")
    did = r["id"]
    w = {"id": "t1", "type": "text", "title": "Meu título", "config": {"text": "oi"}}
    assert (await call(env, action="add_widget", id=did, widget=w))["ok"]
    assert build_snapshot(svc.get(did))["widgets"][0]["title"] == "Meu título"
    assert "Meu título" in svc.get_text(did)
    assert (await call(env, action="update_widget", id=did, widget_id="t1", patch={"title": "Novo"}))["ok"]
    assert build_snapshot(svc.get(did))["widgets"][0]["title"] == "Novo"
    assert "Novo" in svc.get_text(did)
