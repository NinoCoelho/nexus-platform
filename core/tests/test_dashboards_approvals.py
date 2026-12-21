# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Human approval store: the agent cannot expose a dashboard by writing the vault YAML."""

from __future__ import annotations

import asyncio

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_core.dashboards import DashboardPublisher, DashboardService
from platform_core.dashboards.approvals import ApprovalStore, sources_fingerprint
from platform_core.dashboards.model import DashboardError
from platform_core.dashboards.publisher import SinkResult
from platform_core.server.routes.dashboards import router


class FakeSink:
    def __init__(self):
        self.pushed: list[dict] = []

    async def push(self, snapshot):
        self.pushed.append(snapshot)
        return SinkResult()

    async def unpublish(self, slug):
        return SinkResult()


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    (v / "a.md").write_text("aaa", encoding="utf-8")
    (v / "b.md").write_text("bbb", encoding="utf-8")
    svc = DashboardService(lambda: v, approvals=ApprovalStore(tmp_path / "dashboards.db"))
    sink = FakeSink()
    pub = DashboardPublisher(svc, sink, debounce=0.02)
    d = svc.create("Painel")
    svc.add_widget(d.id, {"id": "t", "type": "text", "config": {"text": "x"}})
    svc.add_widget(d.id, {"id": "n", "type": "note", "source": "a.md"})
    return svc, pub, sink, d.id, v


def vault_write(v, did, mutate):
    """Simulates the agent's vault_write on the YAML (no service, no actor)."""
    p = v / "dashboards" / f"{did}.yaml"
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    mutate(doc)
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")


def _approve_diag(svc, pub, did, v, r, pending) -> str:
    """Failure-only context for the intermittent ``pending_approval`` after approve."""
    import threading

    doc = yaml.safe_load((v / "dashboards" / f"{did}.yaml").read_text(encoding="utf-8"))
    rec = svc.approvals.get(did)
    return (
        f"status={r.status_code} pending={pending}\n"
        f"approval_record={rec}\n"
        f"yaml_access={doc.get('access')}\n"
        f"service_pending_now={svc.pending_approval(did)}\n"
        f"inflight_tasks={len(pub._tasks)} timers={len(pub._timers)} pushed={len(pub.sink.pushed)}\n"
        f"threads={[t.name for t in threading.enumerate()]}"
    )


async def eventually(pub, cond, timeout=5.0):
    """Wait for ``cond()`` instead of a fixed sleep: the push is a chain of tasks that
    ``drain()`` (which only awaits the tasks existing at that instant) can miss on a slow runner."""
    deadline = asyncio.get_running_loop().time() + timeout
    while not cond():
        assert asyncio.get_running_loop().time() < deadline, "condition not met in time"
        await asyncio.sleep(0.02)
        await pub.drain()


async def indexed(pub, did):
    pub.handle_event({"type": "vault.indexed", "path": f"dashboards/{did}.yaml"})
    await asyncio.sleep(0.15)
    await pub.drain()


async def test_yaml_public_without_approval_publishes_nothing(ctx):
    svc, pub, sink, did, v = ctx
    vault_write(v, did, lambda doc: doc.__setitem__("access", {"mode": "public"}))
    await indexed(pub, did)
    assert sink.pushed == []
    assert pub.publish_status(did)["pending_approval"] == {
        "reason": "acesso elevado fora da tela", "requested_mode": "public"}
    assert svc.list()[0]["effective_access"] == "private"
    with pytest.raises(DashboardError):
        await pub.publish(did)
    assert sink.pushed == []


async def test_yaml_public_with_restricted_approval_is_published_as_restricted(ctx):
    svc, pub, sink, did, v = ctx
    svc.set_access(did, {"mode": "restricted", "groups": ["g"]}, "agent")
    await pub.drain()
    assert sink.pushed
    vault_write(v, did, lambda doc: doc["access"].__setitem__("mode", "public"))
    await indexed(pub, did)  # identical snapshot (still restricted) is deduped
    assert all(s["access"]["mode"] == "restricted" for s in sink.pushed)
    assert pub.publish_status(did)["pending_approval"]["requested_mode"] == "public"


async def test_source_swap_by_file_holds_snapshot_and_keeps_old(ctx):
    svc, pub, sink, did, v = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    assert len(sink.pushed) == 1 and sink.pushed[0]["widgets"][1]["data"]["content"] == "aaa" \
        if "content" in (sink.pushed[0]["widgets"][1]["data"] or {}) else len(sink.pushed) == 1
    n = len(sink.pushed)

    def swap(doc):
        for w in doc["widgets"]:
            if w["id"] == "n":
                w["source"] = "b.md"

    vault_write(v, did, swap)
    await indexed(pub, did)
    assert len(sink.pushed) == n  # nothing new reached the gateway; the old one stays
    assert "bbb" not in str(sink.pushed)
    assert pub.publish_status(did)["pending_approval"] == {"reason": "fontes alteradas", "requested_mode": "public"}
    assert svc.list()[0]["effective_access"] == "public"  # not unpublished


async def test_title_layout_and_set_data_still_publish(ctx):
    svc, pub, sink, did, v = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    await pub.drain()
    n = len(sink.pushed)
    svc.set_data(did, "t", "novo")
    await pub.drain()
    vault_write(v, did, lambda doc: (doc.__setitem__("title", "Outro"),
                                     doc["widgets"][0].__setitem__("x", 3)))
    await indexed(pub, did)
    assert len(sink.pushed) > n
    assert sink.pushed[-1]["title"] == "Outro" and sink.pushed[-1]["access"]["mode"] == "public"
    assert pub.publish_status(did)["pending_approval"] is None


async def test_removing_a_source_is_not_pending(ctx):
    svc, pub, sink, did, v = ctx
    svc.set_access(did, {"mode": "public"}, "ui")
    svc.remove_widget(did, "n", "agent")
    await pub.drain()
    assert pub.publish_status(did)["pending_approval"] is None
    assert len(sink.pushed[-1]["widgets"]) == 1


async def test_approve_via_ui_releases(ctx):
    svc, pub, sink, did, v = ctx
    app = FastAPI()
    app.include_router(router)
    app.state.dashboard_service = svc
    app.state.dashboard_publisher = pub
    vault_write(v, did, lambda doc: doc.__setitem__("access", {"mode": "public"}))
    await indexed(pub, did)
    assert sink.pushed == []
    pub._loop = asyncio.get_running_loop()  # as after start(); the route runs in a worker thread
    client = TestClient(app)
    got = await asyncio.to_thread(client.get, f"/dashboards/{did}")
    assert got.json()["publish_status"]["pending_approval"]["requested_mode"] == "public"
    r = await asyncio.to_thread(client.post, f"/dashboards/{did}/approve")
    pending = r.json()["publish_status"]["pending_approval"]
    # Intermittent on CI (2 vCPU): the response still carried pending_approval. The cause is
    # unknown, so dump what decides it (the stored approval, the YAML access, in-flight tasks).
    assert r.status_code == 200 and pending is None, _approve_diag(svc, pub, did, v, r, pending)
    await eventually(pub, lambda: sink.pushed and sink.pushed[-1]["access"]["mode"] == "public")


def test_agent_approves_only_up_to_restricted(ctx):
    svc, _, _, did, v = ctx
    vault_write(v, did, lambda doc: doc.__setitem__("access", {"mode": "public"}))
    svc.approve(did, "agent")
    assert svc.approvals.get(did)["approved_mode"] == "private"  # public is never recorded for the agent
    assert svc.effective(svc.get(did))[0].access.mode == "private"
    svc.set_access(did, {"mode": "restricted"}, "agent")
    assert svc.approvals.get(did)["approved_mode"] == "restricted"
    svc.approve(did, "ui")
    assert svc.approvals.get(did)["approved_mode"] == "restricted"


def test_no_record_is_private_and_migration(ctx):
    svc, _, _, did, v = ctx
    vault_write(v, did, lambda doc: doc.__setitem__("access", {"mode": "public"}))
    svc.approvals.delete(did)  # pre-existing dashboard, no record
    d, pending = svc.effective(svc.get(did))
    assert d.access.mode == "private" and pending["reason"] == "acesso elevado fora da tela"


def test_fingerprint_is_order_independent(ctx):
    svc, _, _, did, _ = ctx
    svc.add_widget(did, {"id": "m", "type": "note", "source": "b.md"})
    d = svc.get(did)
    fp = sources_fingerprint(d)
    d.widgets.reverse()
    assert sources_fingerprint(d) == fp
    d.widgets[0].x = 9
    d.title = "z"
    assert sources_fingerprint(d) == fp
    d.widgets[0].source = "c.md"
    assert sources_fingerprint(d) != fp
