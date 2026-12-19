# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""GatewaySink over httpx.MockTransport + dashboard_wiring env selection."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from platform_core.dashboards import GatewaySink, NullSink
from platform_core.server import dashboard_wiring

TOKEN = "tok-secret-123"


def _sink(handler, **kw):
    kw.setdefault("backoff", 0)
    return GatewaySink("http://gw/", TOKEN, transport=httpx.MockTransport(handler), **kw)


async def test_push_sends_put_with_bearer_and_body():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, json={"slug": "meu", "version": 1})

    snap = {"slug": "meu", "title": "T", "widgets": []}
    res = await _sink(handler).push(snap)
    assert res.ok and res.version == 1 and res.retryable is False
    assert len(seen) == 1
    r = seen[0]
    assert r.method == "PUT" and str(r.url) == "http://gw/dashboards-pub/meu"
    assert r.headers["authorization"] == f"Bearer {TOKEN}"
    assert json.loads(r.content) == snap


async def test_unpublish_sends_delete():
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(204)

    assert (await _sink(handler).unpublish("meu")).ok
    assert [(r.method, r.url.path) for r in seen] == [("DELETE", "/dashboards-pub/meu")]
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize("status", [401, 403, 409, 422])
async def test_4xx_no_retry_no_raise(status, caplog):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(status, json={"detail": {"code": "feature_disabled"}})

    res = await _sink(handler).push({"slug": "meu"})
    assert len(calls) == 1
    assert (res.ok, res.status, res.code, res.retryable) == (False, status, "feature_disabled", False)
    assert TOKEN not in caplog.text


async def test_5xx_retries_bounded_then_gives_up(caplog):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(503)

    res = await _sink(handler, max_attempts=3).push({"slug": "meu"})
    assert len(calls) == 3
    assert (res.ok, res.status, res.retryable) == (False, 503, True)
    assert TOKEN not in caplog.text


async def test_5xx_then_success_stops_retrying():
    codes = iter([502, 200])
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(next(codes))

    assert (await _sink(handler).push({"slug": "meu"})).ok
    assert len(calls) == 2


async def test_network_error_retries_and_does_not_raise():
    calls = []

    def handler(req):
        calls.append(1)
        raise httpx.ConnectError("boom")

    res = await _sink(handler, max_attempts=2).unpublish("meu")
    assert len(calls) == 2
    assert (res.ok, res.code, res.retryable) == (False, "network_error", True)


async def test_top_level_code_body_and_delete_404_idempotent():
    res = await _sink(lambda r: httpx.Response(409, json={"detail": "x", "code": "slug_taken"})).push({"slug": "a"})
    assert (res.status, res.code, res.retryable) == (409, "slug_taken", False)
    assert (await _sink(lambda r: httpx.Response(404, json={"detail": "nf"})).unpublish("a")).ok


async def test_snapshot_without_slug_fails_without_request():
    res = await _sink(lambda r: pytest.fail("no request expected")).push({})
    assert not res.ok and res.retryable is False


def test_wiring_sink_selection(monkeypatch):
    monkeypatch.delenv("NEXUS_PLATFORM_GATEWAY_URL", raising=False)
    monkeypatch.delenv("NEXUS_INSTANCE_TOKEN", raising=False)
    assert dashboard_wiring._gateway_sink() is None
    monkeypatch.setenv("NEXUS_PLATFORM_GATEWAY_URL", "http://gw")
    assert dashboard_wiring._gateway_sink() is None  # token missing
    monkeypatch.setenv("NEXUS_INSTANCE_TOKEN", TOKEN)
    assert isinstance(dashboard_wiring._gateway_sink(), GatewaySink)


@pytest.fixture
def wiring_env(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    monkeypatch.setattr(dashboard_wiring, "vault_root", lambda: v)
    monkeypatch.setattr(dashboard_wiring, "home_root", lambda: tmp_path / "home")  # never the real home
    from platform_core import host_policy

    monkeypatch.setattr(host_policy, "feature_allowed", lambda name: True)
    return v


async def test_standalone_uses_null_sink(wiring_env, monkeypatch):
    monkeypatch.delenv("NEXUS_PLATFORM_GATEWAY_URL", raising=False)
    monkeypatch.delenv("NEXUS_INSTANCE_TOKEN", raising=False)
    app = SimpleNamespace(state=SimpleNamespace())
    await dashboard_wiring.start_dashboards(app)
    try:
        assert isinstance(app.state.dashboard_publisher.sink, NullSink)
    finally:
        await dashboard_wiring.stop_dashboards(app)


async def test_gateway_env_wires_sink_and_republishes(wiring_env, monkeypatch):
    from platform_core.dashboards import DashboardService

    from platform_core.dashboards.approvals import ApprovalStore

    # same db the wiring opens (home/dashboards.db): the human approval survives restarts
    svc = DashboardService(lambda: wiring_env, approvals=ApprovalStore(wiring_env.parent / "home" / "dashboards.db"))
    d = svc.create("Painel")
    svc.add_widget(d.id, {"id": "t", "type": "text", "config": {"text": "a"}})
    svc.set_access(d.id, {"mode": "public", "groups": [], "users": []}, "ui")
    svc.create("Privado")  # private: must not be pushed

    monkeypatch.setenv("NEXUS_PLATFORM_GATEWAY_URL", "http://gw")
    monkeypatch.setenv("NEXUS_INSTANCE_TOKEN", TOKEN)
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path))
        return httpx.Response(200, json={})

    real = GatewaySink
    monkeypatch.setattr(
        dashboard_wiring, "GatewaySink",
        lambda b, t: real(b, t, transport=httpx.MockTransport(handler), backoff=0),
    )
    app = SimpleNamespace(state=SimpleNamespace())
    await dashboard_wiring.start_dashboards(app)
    pub = app.state.dashboard_publisher
    try:
        assert isinstance(pub.sink, real)
        for _ in range(100):  # republish runs as a background task
            if seen:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        assert seen == [("PUT", f"/dashboards-pub/{svc.get(d.id).slug}")]
    finally:
        await dashboard_wiring.stop_dashboards(app)
