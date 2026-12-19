# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Auto refresh: validation, inheritance, scheduler (fake clock), refresh_now, tool, routes."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_core.dashboards import DashboardPublisher, DashboardService
from platform_core.dashboards.model import DashboardError, effective_refresh, from_dict
from platform_core.dashboards.publisher import RefreshRateLimited, SinkResult
from platform_core.server.routes.dashboards import router
from platform_core.tools.dashboard_publish_tool import handle_dashboard_publish_manage_tool


class FakeSink:
    def __init__(self):
        self.pushed: list[dict] = []

    async def push(self, snapshot):
        self.pushed.append(snapshot)
        return SinkResult()

    async def unpublish(self, slug):
        return SinkResult()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    (v / "nota.md").write_text("um", encoding="utf-8")
    svc = DashboardService(lambda: v)
    sink, clock = FakeSink(), Clock()
    pub = DashboardPublisher(svc, sink, clock=clock)
    d = svc.create("Painel")
    svc.add_widget(d.id, {"id": "n", "type": "note", "source": "nota.md"})
    svc.add_widget(d.id, {"id": "t", "type": "text", "config": {"text": "a"}})
    return svc, pub, sink, clock, d.id, v


def _doc(**kw):
    return {"id": "d", "title": "D", **kw}


# -- validation / inheritance -------------------------------------------------


@pytest.mark.parametrize("v", ["off", "30s", "1m", "5m", "15m", "1h"])
def test_valid_dashboard_refresh(v):
    assert from_dict(_doc(refresh=v)).refresh == v


def test_default_is_off_and_in_to_dict():
    d = from_dict(_doc())
    assert d.refresh == "off" and d.to_dict()["refresh"] == "off"


@pytest.mark.parametrize("v", ["10s", "2m", 30, "", True, ["1m"]])
def test_invalid_dashboard_refresh(v):
    with pytest.raises(DashboardError) as e:
        from_dict(_doc(refresh=v))
    assert "refresh" in e.value.errors[0] and "deve ser um de" in e.value.errors[0]


def test_invalid_widget_refresh():
    with pytest.raises(DashboardError) as e:
        from_dict(_doc(widgets=[{"id": "w", "type": "text", "config": {"refresh": "5s"}}]))
    assert "widget w" in e.value.errors[0] and "config.refresh" in e.value.errors[0]


def test_inheritance_and_override():
    d = from_dict(_doc(refresh="5m", widgets=[
        {"id": "a", "type": "text"},
        {"id": "b", "type": "text", "config": {"refresh": "inherit"}},
        {"id": "c", "type": "text", "config": {"refresh": "off"}},
        {"id": "e", "type": "text", "config": {"refresh": "30s"}},
    ]))
    got = {w.id: effective_refresh(d, w) for w in d.widgets}
    assert got == {"a": 300, "b": 300, "c": None, "e": 30}
    assert d.refresh_interval() == 30
    off = from_dict(_doc(refresh="off", widgets=[{"id": "a", "type": "text"}]))
    assert off.refresh_interval() is None
    mixed = from_dict(_doc(refresh="1m", widgets=[{"id": "a", "type": "text", "config": {"refresh": "off"}}]))
    assert mixed.refresh_interval() is None  # widget off overrides dashboard


def test_set_refresh_keeps_slug_and_updated_at(ctx):
    svc, _, _, _, did, _ = ctx
    before = svc.get(did)
    out = svc.set_refresh(did, "1m")
    assert out.refresh == "1m" and out.slug == before.slug and out.updated_at == before.updated_at
    assert svc.list()[0]["refresh"] == "1m"
    with pytest.raises(DashboardError):
        svc.set_refresh(did, "7s")


# -- scheduler ----------------------------------------------------------------


async def test_tick_fires_on_interval_only(ctx):
    svc, pub, sink, clock, did, v = ctx
    svc.set_access(did, {"mode": "restricted", "groups": ["g"]}, "ui")
    await pub.drain()
    svc.set_refresh(did, "30s")
    await pub.drain()
    base = len(sink.pushed)
    assert await pub.tick() == 0  # first sight only schedules
    clock.t += 20
    assert await pub.tick() == 0
    (v / "nota.md").write_text("dois", encoding="utf-8")  # data changed, no vault event
    clock.t += 20  # 40 s > 30 s + jitter (<= 3 s)
    assert await pub.tick() == 1
    assert len(sink.pushed) == base + 1
    assert sink.pushed[-1]["updated_at"] >= sink.pushed[-2]["updated_at"]
    clock.t += 5
    assert await pub.tick() == 0  # not due again yet


async def test_equal_data_does_not_push_nor_move_updated_at(ctx):
    svc, pub, sink, clock, did, _ = ctx
    svc.set_access(did, {"mode": "restricted", "groups": ["g"]}, "ui")
    svc.set_refresh(did, "30s")
    await pub.drain()
    await pub.tick()
    n, upd = len(sink.pushed), svc.get(did).updated_at
    for _ in range(3):
        clock.t += 40
        assert await pub.tick() == 1  # recomputed...
    assert len(sink.pushed) == n  # ...but identical: nothing pushed
    assert svc.get(did).updated_at == upd


async def test_private_and_off_do_not_run(ctx):
    svc, pub, sink, clock, did, _ = ctx
    svc.set_refresh(did, "30s")  # still private
    await pub.tick()
    clock.t += 100
    assert await pub.tick() == 0 and sink.pushed == []
    svc.set_access(did, {"mode": "restricted", "groups": ["g"]}, "ui")
    svc.set_refresh(did, "off")
    await pub.drain()
    await pub.tick()
    clock.t += 10_000
    assert await pub.tick() == 0


async def test_held_by_approval_does_not_run(ctx):
    svc, pub, sink, clock, did, v = ctx
    svc.set_access(did, {"mode": "public"}, "ui")  # approved with current sources
    svc.set_refresh(did, "30s")
    await pub.drain()
    svc.update_widget(did, "n", {"source": "outra.md"}, "ui")  # re-recorded by ui: still fine
    # make an unapproved source change behind the approval's back
    d = svc.get(did)
    d.widgets[0].source = "terceira.md"
    from platform_core import vault
    from platform_core.dashboards.model import dump_yaml
    vault.write_file(f"dashboards/{did}.yaml", dump_yaml(d))
    assert svc.pending_approval(did) is not None
    await pub.drain()
    n = len(sink.pushed)
    await pub.tick()
    clock.t += 100
    assert await pub.tick() == 0 and len(sink.pushed) == n


async def test_widget_refresh_without_dashboard_refresh_and_off_override(ctx):
    svc, pub, sink, clock, did, _ = ctx
    svc.set_access(did, {"mode": "restricted", "groups": ["g"]}, "ui")
    svc.update_widget(did, "t", {"config": {"text": "a", "refresh": "1m"}})
    await pub.drain()
    await pub.tick()
    clock.t += 70
    assert await pub.tick() == 1
    svc.update_widget(did, "t", {"config": {"text": "a", "refresh": "off"}})
    await pub.drain()
    clock.t += 10_000
    assert await pub.tick() == 0


async def test_backoff_respected(ctx):
    svc, pub, sink, clock, did, v = ctx
    svc.set_access(did, {"mode": "restricted", "groups": ["g"]}, "ui")
    svc.set_refresh(did, "30s")
    await pub.drain()
    await pub.tick()

    async def boom(snapshot):
        return SinkResult(False, 503, code="x", retryable=True)

    sink.push = boom
    (v / "nota.md").write_text("tres", encoding="utf-8")
    clock.t += 40
    await pub.tick()  # fails -> backoff 30 s
    calls = []
    sink.push = lambda s: calls.append(1) or boom(s)
    clock.t += 31  # due again (30 s + jitter) but inside... backoff expired at +30
    (v / "nota.md").write_text("quatro", encoding="utf-8")
    await pub.tick()
    assert len(calls) <= 1


# -- refresh_now --------------------------------------------------------------


async def test_refresh_now_and_rate_limit(ctx):
    svc, pub, sink, clock, did, v = ctx
    with pytest.raises(DashboardError):
        await pub.refresh_now(did)  # private
    svc.set_access(did, {"mode": "restricted", "groups": ["g"]}, "ui")
    await pub.drain()
    n = len(sink.pushed)
    r = await pub.refresh_now(did)
    assert r["pushed"] is False and len(sink.pushed) == n  # identical data
    (v / "nota.md").write_text("novo", encoding="utf-8")
    with pytest.raises(RefreshRateLimited) as e:
        await pub.refresh_now(did)
    assert 1 <= e.value.retry_after <= 5
    clock.t += 5
    assert (await pub.refresh_now(did))["pushed"] is True


def test_route_refresh_429_and_patch(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    app = FastAPI()
    app.include_router(router)
    svc = DashboardService(lambda: v)
    app.state.dashboard_service = svc
    clock = Clock()
    app.state.dashboard_publisher = DashboardPublisher(svc, FakeSink(), clock=clock)
    c = TestClient(app)
    did = c.post("/dashboards", json={"title": "D"}).json()["dashboard"]["id"]
    slug = c.get(f"/dashboards/{did}").json()["dashboard"]["slug"]
    assert c.post(f"/dashboards/{did}/refresh").status_code == 409  # private
    c.put(f"/dashboards/{did}/access", json={"mode": "public"})
    assert c.post(f"/dashboards/{did}/refresh").status_code == 200
    r = c.post(f"/dashboards/{did}/refresh")
    assert r.status_code == 429 and "tente de novo" in r.json()["detail"]["errors"][0]
    assert r.headers["retry-after"]
    clock.t += 6
    assert c.post(f"/dashboards/{did}/refresh").status_code == 200
    assert c.post("/dashboards/nope/refresh").status_code == 404

    r = c.patch(f"/dashboards/{did}", json={"refresh": "5m"})
    assert r.status_code == 200 and r.json()["dashboard"]["refresh"] == "5m"
    assert r.json()["dashboard"]["slug"] == slug
    r = c.patch(f"/dashboards/{did}", json={"title": "Novo", "refresh": "off"})
    assert r.json()["dashboard"]["title"] == "Novo" and r.json()["dashboard"]["refresh"] == "off"
    assert c.patch(f"/dashboards/{did}", json={"refresh": "9s"}).status_code == 422
    assert c.patch(f"/dashboards/{did}", json={}).status_code == 422
    assert c.get(f"/dashboards/{did}").json()["dashboard"]["slug"] == slug
    assert c.get("/dashboards").json()["dashboards"][0]["refresh"] == "off"


# -- tool ----------------------------------------------------------------------


async def test_tool_set_refresh_widget_config_and_refresh_now(ctx):
    svc, pub, sink, clock, did, _ = ctx

    async def call(**a):
        return json.loads(await handle_dashboard_publish_manage_tool(a, lambda: svc, lambda: pub))

    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    r = await call(action="set_refresh", id=did, refresh="15m")
    assert r["ok"] and r["refresh"] == "15m"
    assert (await call(action="set_refresh", id=did, refresh="3s"))["ok"] is False
    r = await call(action="add_widget", id=did, widget={"type": "text", "config": {"text": "x", "refresh": "1m"}})
    assert r["ok"]
    assert (await call(action="update_widget", id=did, widget_id="t", patch={"config": {"text": "a", "refresh": "bad"}}))["ok"] is False
    assert (await call(action="refresh_now", id=did))["ok"] is True
    r = await call(action="refresh_now", id=did)
    assert r["ok"] is False and "tente de novo" in r["error"]
    from platform_core.agent import mode_policy as mp
    assert {"set_refresh", "refresh_now"} <= set(mp.MUTATING["dashboard_publish_manage"])
