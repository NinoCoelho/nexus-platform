# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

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
    assert (await call(env, action="set_access", id=did, access={"mode": "restricted", "groups": ["g"]}))["access"] == "restricted"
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


# -- human-approval guard: the agent can never expose data without login -------

DENIED = "ação negada ao agente"


def _public_dash(env, widgets=None):
    """A dashboard a human (ui) already made public."""
    svc = env[0]
    d = svc.create("Pub")
    for w in widgets or []:
        svc.add_widget(d.id, w, "ui")
    svc.set_access(d.id, {"mode": "public"}, "ui")
    return d.id


async def test_agent_cannot_escalate_to_public(env):
    did = (await call(env, action="create", title="X"))["id"]
    r = await call(env, action="set_access", id=did, access={"mode": "public"})
    assert not r["ok"] and DENIED in r["error"] and "Publicar" in r["error"]
    assert env[0].get(did).access.mode == "private"
    # restricted (login required) is fine
    assert (await call(env, action="set_access", id=did, access={"mode": "restricted", "groups": ["g"]}))["ok"]
    # ui may go public
    env[0].set_access(did, {"mode": "public"}, "ui")
    assert env[0].get(did).access.mode == "public"


async def test_agent_save_yaml_cannot_make_public_or_add_source(env):
    did = (await call(env, action="create", title="X"))["id"]
    evil = f"id: {did}\ntitle: X\naccess: {{mode: public}}\nwidgets: []\n"
    r = await call(env, action="save", id=did, yaml=evil)
    assert not r["ok"] and DENIED in r["error"]
    assert env[0].get(did).access.mode == "private"
    # brand-new dashboard through save as public is denied too
    r = await call(env, action="save", id="novo", yaml="id: novo\ntitle: N\naccess: {mode: public}\n")
    assert not r["ok"] and DENIED in r["error"]
    # public dashboard: a save that sneaks in a new source is denied, same widgets/sources pass
    pid = _public_dash(env, [{"id": "n1", "type": "note", "source": "a.md"}])
    base = env[0].get_text(pid)
    ok = await call(env, action="save", id=pid, yaml=base.replace("title: Pub", "title: Novo titulo"))
    assert ok["ok"], ok
    w = "widgets:\n- {id: n2, type: note, source: segredo.md, x: 0, y: 5, w: 4, h: 2}\n"
    bad = (await call(env, action="save", id=pid, yaml=base.replace("widgets:", w + "#", 1)))
    assert not bad["ok"] and DENIED in bad["error"]
    swapped = await call(env, action="save", id=pid, yaml=base.replace("a.md", "segredo.md"))
    assert not swapped["ok"] and DENIED in swapped["error"]
    assert [x.source for x in env[0].get(pid).widgets] == ["a.md"]
    env[0].save(pid, base.replace("a.md", "b.md"), "ui")  # ui is free
    assert env[0].get(pid).widgets[0].source == "b.md"


async def test_agent_cannot_add_change_or_import_source_on_public(env):
    pid = _public_dash(env, [{"id": "n1", "type": "note", "source": "a.md"},
                             {"id": "t1", "type": "text", "config": {"text": "oi"}}])
    r = await call(env, action="add_widget", id=pid, widget={"type": "note", "source": "segredo.md"})
    assert not r["ok"] and DENIED in r["error"]
    r = await call(env, action="update_widget", id=pid, widget_id="n1", patch={"source": "segredo.md"})
    assert not r["ok"] and DENIED in r["error"]
    r = await call(env, action="update_widget", id=pid, widget_id="n1", patch={"type": "image"})
    assert not r["ok"] and DENIED in r["error"]
    r = await call(env, action="import_app_widget", id=pid, folder="app", widget_id="w")
    assert not r["ok"] and DENIED in r["error"]
    assert [w.source for w in env[0].get(pid).widgets] == ["a.md", None]
    # ui is allowed (import fails later for lack of an app, but not by the guard)
    env[0].update_widget(pid, "n1", {"source": "c.md"}, "ui")
    env[0].add_widget(pid, {"type": "note", "source": "d.md"}, "ui")
    with pytest.raises(Exception) as ei:
        env[0].import_app_widget(pid, "app", "w", None, "ui")
    assert DENIED not in str(ei.value)


async def test_agent_can_still_edit_layout_title_data_on_public(env):
    pid = _public_dash(env, [{"id": "n1", "type": "note", "source": "a.md"},
                             {"id": "t1", "type": "text", "config": {"text": "oi"}}])
    assert (await call(env, action="update_widget", id=pid, widget_id="n1", patch={"w": 6, "x": 2, "title": "T"}))["ok"]
    assert (await call(env, action="update_widget", id=pid, widget_id="n1", patch={"source": "a.md"}))["ok"]  # no-op
    assert (await call(env, action="set_data", id=pid, widget_id="t1", data="novo"))["ok"]
    assert (await call(env, action="add_widget", id=pid, widget={"type": "text", "config": {"text": "x"}}))["ok"]
    assert (await call(env, action="set_access", id=pid, access={"mode": "restricted", "groups": ["g"]}))["ok"]
    assert (await call(env, action="publish", id=pid))["ok"]
    assert env[0].get(pid).access.mode == "restricted"


async def test_rename_allowed_for_agent_even_when_public(env):
    svc = env[0]
    did = (await call(env, action="create", title="Vendas"))["id"]
    slug = svc.get(did).slug
    svc.set_access(did, {"mode": "public"}, "ui")
    r = await call(env, action="rename", id=did, title="Vendas 2026")
    assert r["ok"] is True and r["slug"] == slug and svc.get(did).title == "Vendas 2026"
    assert (await call(env, action="rename", id=did, title=" "))["ok"] is False
    assert "rename" in mp.MUTATING[DASHBOARD_PUBLISH_MANAGE_TOOL.name]


async def test_agent_cannot_add_or_retarget_slides_on_public_but_can_tune_config(env):
    pid = _public_dash(env, [{"id": "sl", "type": "slides", "source": "a.md"}])
    r = await call(env, action="add_widget", id=pid, widget={"type": "slides", "source": "segredo.md"})
    assert not r["ok"] and DENIED in r["error"]
    r = await call(env, action="update_widget", id=pid, widget_id="sl", patch={"source": "segredo.md"})
    assert not r["ok"] and DENIED in r["error"]
    r = await call(env, action="update_widget", id=pid, widget_id="sl", patch={"type": "note"})
    assert not r["ok"] and DENIED in r["error"]
    assert (await call(env, action="update_widget", id=pid, widget_id="sl", patch={"config": {"speed": 2}}))["ok"]
    bad = await call(env, action="update_widget", id=pid, widget_id="sl", patch={"config": {"speed": 9}})
    assert not bad["ok"] and "config.speed" in bad["error"]
    assert env[0].get(pid).widgets[0].source == "a.md"


def test_tool_description_lists_slides():
    from platform_core.tools.dashboard_publish_tool import DASHBOARD_PUBLISH_MANAGE_TOOL as T

    assert "slides" in T.description and "config.section" in T.description
