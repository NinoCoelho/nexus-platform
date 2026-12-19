# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""DashboardPublisher with a fake sink: push rules, private gating, debounce, routes."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_core.dashboards import DashboardPublisher, DashboardService
from platform_core.dashboards.publisher import PublishFailed, SinkResult, referenced_paths
from platform_core.server.routes.dashboards import router


class FakeSink:
    def __init__(self):
        self.pushed: list[dict] = []
        self.unpublished: list[str] = []
        self.result = SinkResult()  # what push/unpublish report

    async def push(self, snapshot):
        self.pushed.append(snapshot)
        return self.result

    async def unpublish(self, slug):
        self.unpublished.append(slug)
        return self.result


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    (v / "nota.md").write_text("um", encoding="utf-8")
    svc = DashboardService(lambda: v)
    sink = FakeSink()
    pub = DashboardPublisher(svc, sink, debounce=0.05)
    d = svc.create("Painel")
    svc.add_widget(d.id, {"id": "t", "type": "text", "config": {"text": "a"}})
    svc.add_widget(d.id, {"id": "n", "type": "note", "source": "nota.md"})
    return svc, pub, sink, d.id, v


async def test_private_never_pushes(ctx):
    svc, pub, sink, did, _ = ctx
    svc.set_data(did, "t", "novo")
    svc.add_widget(did, {"id": "t2", "type": "text", "config": {"text": "b"}})
    await pub.drain()
    assert sink.pushed == []


async def test_set_data_pushes_when_public_and_noop_does_not(ctx):
    svc, pub, sink, did, _ = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    assert len(sink.pushed) == 1  # access change publishes
    svc.set_data(did, "t", "b")
    await pub.drain()
    assert len(sink.pushed) == 2
    t = next(w for w in sink.pushed[-1]["widgets"] if w["id"] == "t")
    assert t["data"]["text"] == "b"
    svc.set_data(did, "t", "b")  # unchanged: nothing persisted, nothing pushed
    await pub.drain()
    assert len(sink.pushed) == 2
    svc.update_widget(did, "t", {"w": 6})
    await pub.drain()
    svc.remove_widget(did, "n")
    await pub.drain()
    assert len(sink.pushed) == 4 and len(sink.pushed[-1]["widgets"]) == 1


async def test_access_to_private_unpublishes_and_delete_unpublishes(ctx):
    svc, pub, sink, did, _ = ctx
    slug = svc.get(did).slug
    svc.set_access(did, {"mode": "restricted", "groups": ["g"]})
    await pub.drain()
    assert sink.pushed[-1]["access"]["mode"] == "restricted"
    svc.set_access(did, {"mode": "private"})
    await pub.drain()
    assert sink.unpublished == [slug]
    svc.delete(did)
    await pub.drain()
    assert sink.unpublished == [slug, slug]


async def test_regenerate_slug_unpublishes_old_and_pushes_new(ctx):
    svc, pub, sink, did, _ = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    old = svc.get(did).slug
    new = svc.regenerate_slug(did).slug
    await pub.drain()
    assert sink.unpublished == [old] and sink.pushed[-1]["slug"] == new != old


async def test_explicit_publish_unpublish(ctx):
    svc, pub, sink, did, _ = ctx
    from platform_core.dashboards import DashboardError

    with pytest.raises(DashboardError):
        await pub.publish(did)
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    n = len(sink.pushed)
    await pub.publish(did)  # forced even if identical
    assert len(sink.pushed) == n + 1
    d = await pub.unpublish(did)
    await pub.drain()
    assert d.access.mode == "private" and sink.unpublished == [d.slug]  # exactly once


async def test_vault_event_debounced_and_only_for_referenced_files(ctx):
    svc, pub, sink, did, v = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    pub.reindex()
    base = len(sink.pushed)
    pub.handle_event({"type": "vault.indexed", "path": "outro.md"})
    pub.handle_event({"type": "vault.updated", "path": "nota.md"})
    await asyncio.sleep(0.15)
    assert len(sink.pushed) == base  # unrelated / wrong event type
    (v / "nota.md").write_text("dois", encoding="utf-8")
    for _ in range(5):
        pub.handle_event({"type": "vault.indexed", "path": "nota.md"})
        await asyncio.sleep(0.01)
    assert len(sink.pushed) == base  # still inside the debounce window
    await asyncio.sleep(0.2)
    assert len(sink.pushed) == base + 1  # five events, one push
    n = next(w for w in sink.pushed[-1]["widgets"] if w["id"] == "n")
    assert n["data"]["markdown"] == "dois"


async def test_vault_event_for_private_dashboard_does_not_push(ctx):
    svc, pub, sink, did, _ = ctx
    pub.reindex()
    pub.handle_event({"type": "vault.indexed", "path": "nota.md"})
    await asyncio.sleep(0.15)
    assert sink.pushed == []


async def test_sink_failure_does_not_break_service(ctx):
    svc, pub, sink, did, _ = ctx

    async def boom(_):
        raise RuntimeError("gateway down")

    sink.push = boom
    svc.set_access(did, {"mode": "public"}, "ui")
    svc.set_data(did, "t", "x")
    await pub.drain()
    assert svc.get(did).widgets[0].config["data"] == "x"


async def test_periodic_refresh_picks_up_external_change(ctx):
    svc, pub, sink, did, v = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    base = len(sink.pushed)
    pub.refresh_interval = 0.05
    await pub.start()
    try:
        (v / "nota.md").write_text("tres", encoding="utf-8")
        await asyncio.sleep(0.25)
    finally:
        await pub.stop()
    assert len(sink.pushed) == base + 1  # changed once, then identical snapshots are skipped


def test_routes_preview_publish_unpublish(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    app = FastAPI()
    app.include_router(router)
    app.state.dashboard_service = DashboardService(lambda: v)
    c = TestClient(app)  # no publisher wired: lazy sink-less one
    did = c.post("/dashboards", json={"title": "D"}).json()["dashboard"]["id"]
    c.post(f"/dashboards/{did}/widgets", json={"id": "t", "type": "text", "config": {"text": "oi"}})
    snap = c.get(f"/dashboards/{did}/snapshot").json()["snapshot"]
    assert snap["version"] == 1 and snap["widgets"][0]["data"]["text"] == "oi"
    assert c.post(f"/dashboards/{did}/publish").status_code == 409  # private
    c.put(f"/dashboards/{did}/access", json={"mode": "public"})
    r = c.post(f"/dashboards/{did}/publish")
    assert r.status_code == 200 and r.json()["delivered"] is False and r.json()["slug"] == snap["slug"]
    r = c.post(f"/dashboards/{did}/unpublish")
    assert r.status_code == 200 and r.json()["dashboard"]["access"]["mode"] == "private"
    assert c.post("/dashboards/nope/publish").status_code == 404
    assert c.get("/dashboards/nope/snapshot").status_code == 404


def _fail(status, code, retryable, message=""):
    return SinkResult(False, status, code, message, retryable)


async def test_failed_push_does_not_record_last_and_is_resent(ctx):
    svc, pub, sink, did, _ = ctx
    sink.result = _fail(503, "http_503", True)
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    n = len(sink.pushed)
    st = pub.publish_status(did)
    assert st["status"] == "error" and st["retryable"] is True and st["last_error_at"]
    sink.result = SinkResult(True, 200, version=3, url="/d/x")
    await pub._refresh(did)  # identical snapshot, but the earlier push never landed
    assert len(sink.pushed) == n + 1
    st = pub.publish_status(did)
    assert st["status"] == "ok" and st["last_error"] is None and st["published_at"] and st["version"] == 3
    await pub._refresh(did)  # now it is recorded: skipped
    assert len(sink.pushed) == n + 1


async def test_retryable_failure_backs_off_in_periodic_refresh(ctx):
    svc, pub, sink, did, _ = ctx
    pub.retry_base = 0.3
    sink.result = _fail(None, "network_error", True)
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    n = len(sink.pushed)
    await pub._refresh(did, respect_backoff=True)  # still inside the backoff window
    assert len(sink.pushed) == n
    await asyncio.sleep(0.35)
    sink.result = SinkResult()
    await pub._refresh(did, respect_backoff=True)
    assert len(sink.pushed) == n + 1 and pub.publish_status(did)["status"] == "ok"


async def test_backoff_is_bounded(ctx):
    svc, pub, sink, did, _ = ctx
    pub.retry_base, pub.retry_max = 10.0, 25.0
    sink.result = _fail(500, "http_500", True)
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    for _ in range(4):
        await pub._push(svc.get(did), force=True)
    attempts, not_before = pub._retry[did]
    import time

    assert attempts == 5 and not_before - time.monotonic() <= 25.0


async def test_non_retryable_failure_recorded_and_not_spammed(ctx):
    svc, pub, sink, did, _ = ctx
    sink.result = _fail(403, "feature_disabled", False, "off")
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    n = len(sink.pushed)
    st = pub.publish_status(did)
    assert st["status"] == "error" and st["last_error_code"] == "feature_disabled"
    assert "off" in st["last_error"] and st["retryable"] is False
    await pub._refresh(did, respect_backoff=True)
    await pub._refresh(did)
    assert len(sink.pushed) == n  # same refused snapshot: no hammering the gateway
    svc.set_data(did, "t", "mudou")  # content changed: tried again
    await pub.drain()
    assert len(sink.pushed) == n + 1
    with pytest.raises(PublishFailed) as ei:
        await pub.publish(did)  # explicit publish always tries and reports
    assert ei.value.result.code == "feature_disabled"


async def test_unpublish_failure_raises_and_keeps_dashboard_public(ctx):
    svc, pub, sink, did, _ = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    sink.result = _fail(401, "unauthorized", False)
    with pytest.raises(PublishFailed):
        await pub.unpublish(did)
    assert svc.get(did).access.mode == "public"
    sink.result = SinkResult()
    assert (await pub.unpublish(did)).access.mode == "private"


async def test_access_private_unpublish_failure_is_retried_periodically(ctx):
    svc, pub, sink, did, _ = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    slug = svc.get(did).slug
    sink.result = _fail(502, "http_502", True)
    svc.set_access(did, {"mode": "private"})
    await pub.drain()
    assert pub._unpub_retry == {slug}
    sink.result = SinkResult()
    pub.refresh_interval = 0.05
    await pub.start()
    try:
        await asyncio.sleep(0.2)
    finally:
        await pub.stop()
    assert not pub._unpub_retry and sink.unpublished.count(slug) >= 2


async def test_publish_startup_helper_is_public(ctx):
    _, pub, _, _, _ = ctx
    assert hasattr(pub, "spawn") and not hasattr(pub, "_spawn")


def _routes_app(tmp_path, monkeypatch, sink):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    app = FastAPI()
    app.include_router(router)
    svc = DashboardService(lambda: v)
    app.state.dashboard_service = svc
    app.state.dashboard_publisher = DashboardPublisher(svc, sink)
    c = TestClient(app)
    did = c.post("/dashboards", json={"title": "D"}).json()["dashboard"]["id"]
    c.put(f"/dashboards/{did}/access", json={"mode": "public"})
    return c, did, sink


def test_route_publish_ok_returns_slug_url_version(tmp_path, monkeypatch):
    sink = FakeSink()
    sink.result = SinkResult(True, 200, url="/d/abc", version=7)
    c, did, _ = _routes_app(tmp_path, monkeypatch, sink)
    r = c.post(f"/dashboards/{did}/publish")
    assert r.status_code == 200
    b = r.json()
    assert b["url"] == "/d/abc" and b["version"] == 7 and b["slug"]
    ps = c.get(f"/dashboards/{did}").json()["publish_status"]
    assert ps["status"] == "ok" and ps["published_at"] and ps["last_error"] is None
    assert c.get(f"/dashboards/{did}/snapshot").json()["publish_status"]["status"] == "ok"


@pytest.mark.parametrize("status,code", [(403, "feature_disabled"), (409, "slug_taken"), (401, "unauthorized")])
def test_route_publish_gateway_refusal_is_502_with_code(tmp_path, monkeypatch, status, code):
    sink = FakeSink()
    c, did, _ = _routes_app(tmp_path, monkeypatch, sink)
    sink.result = _fail(status, code, False)
    r = c.post(f"/dashboards/{did}/publish")
    assert r.status_code == 502
    d = r.json()["detail"]
    assert d["code"] == code and d["status"] == status and "Gateway" in d["message"]
    ps = c.get(f"/dashboards/{did}").json()["publish_status"]
    assert ps["status"] == "error" and ps["last_error_code"] == code
    assert c.get(f"/dashboards/{did}/snapshot").json()["publish_status"]["status"] == "error"


def test_route_unpublish_failure_502_then_ok(tmp_path, monkeypatch):
    sink = FakeSink()
    c, did, _ = _routes_app(tmp_path, monkeypatch, sink)
    sink.result = _fail(503, "http_503", True)
    r = c.post(f"/dashboards/{did}/unpublish")
    assert r.status_code == 502 and r.json()["detail"]["retryable"] is True
    assert c.get(f"/dashboards/{did}").json()["dashboard"]["access"]["mode"] == "public"
    sink.result = SinkResult()
    assert c.post(f"/dashboards/{did}/unpublish").status_code == 200


# -- rename (title only; address stable) ----------------------------------------


def test_route_rename_validates_and_keeps_slug(tmp_path, monkeypatch):
    c, did, _ = _routes_app(tmp_path, monkeypatch, FakeSink())
    slug = c.get(f"/dashboards/{did}").json()["dashboard"]["slug"]
    r = c.patch(f"/dashboards/{did}", json={"title": "  Novo nome  "})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["dashboard"]["title"] == "Novo nome" and r.json()["dashboard"]["slug"] == slug
    assert c.get(f"/dashboards/{did}").json()["dashboard"]["slug"] == slug
    for bad in ("", "   ", "x" * 81):
        r = c.patch(f"/dashboards/{did}", json={"title": bad})
        assert r.status_code == 422 and "título" in r.json()["detail"]["errors"][0]
    assert c.patch(f"/dashboards/{did}", json={"title": "x" * 80}).status_code == 200
    assert c.patch("/dashboards/nope", json={"title": "A"}).status_code == 404


async def test_rename_republishes_same_slug_new_title_without_touching_updated_at(ctx):
    svc, pub, sink, did, _ = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    before = svc.get(did)
    n = len(sink.pushed)
    svc.rename(did, "Outro título")
    await pub.drain()
    after = svc.get(did)
    assert after.slug == before.slug and after.updated_at == before.updated_at
    assert len(sink.pushed) == n + 1
    snap = sink.pushed[-1]
    assert snap["slug"] == before.slug and snap["title"] == "Outro título"
    assert snap["updated_at"] == sink.pushed[-2]["updated_at"]


def test_list_has_pending_approval_and_publish_status(tmp_path, monkeypatch):
    c, did, _ = _routes_app(tmp_path, monkeypatch, FakeSink())  # approved public via UI
    item = c.get("/dashboards").json()["dashboards"][0]
    assert item["pending_approval"] is None and item["publish_status"]["pending_approval"] is None
    assert set(item["publish_status"]) == set(c.get(f"/dashboards/{did}").json()["publish_status"])
    c.put(f"/dashboards/{did}/access", json={"mode": "restricted"})
    c.post(f"/dashboards/{did}/approve")
    # an out-of-band edit to public (not approved by a human) must show up as pending
    v = tmp_path / "vault" / "dashboards" / f"{did}.yaml"
    v.write_text(v.read_text(encoding="utf-8").replace("mode: restricted", "mode: public"), encoding="utf-8")
    item = c.get("/dashboards").json()["dashboards"][0]
    assert item["pending_approval"]["requested_mode"] == "public" and item["pending_approval"]["reason"]
    assert item["publish_status"]["pending_approval"] == item["pending_approval"]


async def test_md_edit_republishes_slides_and_section(ctx):
    svc, pub, sink, did, v = ctx
    (v / "deck.md").write_text("# A\num\n## B\ndois\n", encoding="utf-8")
    svc.add_widget(did, {"id": "sl", "type": "slides", "source": "deck.md", "config": {"grouping": "per_heading"}})
    svc.add_widget(did, {"id": "se", "type": "note", "source": "deck.md", "config": {"section": "A > B"}})
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    pub.reindex()
    assert "deck.md" in referenced_paths(svc.get(did))
    base = len(sink.pushed)
    (v / "deck.md").write_text("# A\num\n## B\ndois EDITADO\n", encoding="utf-8")
    pub.handle_event({"type": "vault.indexed", "path": "deck.md"})
    await asyncio.sleep(0.3)
    assert len(sink.pushed) == base + 1
    ws = {w["id"]: w["data"] for w in sink.pushed[-1]["widgets"]}
    assert ws["sl"]["slides"][1]["markdown"] == "dois EDITADO"
    assert ws["se"]["markdown"] == "## B\ndois EDITADO" and "um" not in ws["se"]["markdown"]
    assert "A" not in ws["se"]["markdown"].replace("EDITADO", "")  # only the excerpt leaves the vault
