# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Workflow HTTP routes + can_workflows group gate."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_core.server.routes.workflows import router
from platform_core.workflows import WorkflowStore
from platform_core.workflows.service import WorkflowService

WF = """
id: flow
name: Flow
triggers: [{type: webhook}]
stages:
  - {id: a, type: tool, tool: echo}
  - {id: b, type: gate, run_after: [a], prompt: "ok?"}
"""


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    allowed = {"on": True}

    async def tool_call(name, args):
        return "ok"

    store = WorkflowStore(tmp_path / "wf.db")
    svc = WorkflowService(store, lambda: vault, tool_call=tool_call, allowed=lambda: allowed["on"])
    app = FastAPI()
    app.include_router(router)
    app.state.workflow_service = svc
    yield TestClient(app), allowed, svc
    store.close()


def test_group_gate_returns_403_and_blocks_everything(ctx):
    c, allowed, svc = ctx
    allowed["on"] = False
    assert c.get("/workflows").status_code == 403
    assert c.put("/workflows/flow", json={"yaml": WF}).status_code == 403
    with pytest.raises(PermissionError):
        import asyncio
        asyncio.run(svc.run("flow"))


def test_missing_service_is_503():
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/workflows").status_code == 503


def test_invalid_save_is_422_with_all_errors(ctx):
    c, _, _ = ctx
    r = c.put("/workflows/flow", json={"yaml": "id: flow\nstages:\n  - {id: a, type: nope}"})
    assert r.status_code == 422
    assert any("unknown type" in e for e in r.json()["detail"]["errors"])
    assert c.get("/workflows").json()["workflows"] == []


def test_save_get_graph_enable_run_resume(ctx):
    c, _, svc = ctx
    assert c.put("/workflows/flow", json={"yaml": WF}).json()["ok"]
    g = c.get("/workflows/flow").json()
    assert g["graph"]["valid"] and g["graph"]["edges"] == [["a", "b"]]
    assert [n["type"] for n in g["graph"]["nodes"]] == ["tool", "gate"]
    assert g["enabled"] is False and g["webhook_path"] is None

    en = c.post("/workflows/flow/enable").json()
    assert en["enabled"] and en["webhook_path"].startswith("/webhook/")

    run = c.post("/workflows/flow/run", json={"input": {}}).json()
    import asyncio
    asyncio.run(asyncio.sleep(0))  # let the detached task start (TestClient loop differs)
    status = c.get(f"/workflows/runs/{run['run_id']}")
    assert status.status_code == 200

    assert c.get("/workflows/nope").status_code == 404
    assert c.get("/workflows/runs/nope").status_code == 404
    assert c.delete("/workflows/flow").json()["ok"]


def test_validate_endpoint(ctx):
    c, _, _ = ctx
    assert c.post("/workflows/validate", json={"yaml": WF}).json()["ok"]
    assert not c.post("/workflows/validate", json={"yaml": "id: X"}).json()["ok"]


def test_gateway_flag_is_opt_in():
    from nexus_platform_server.capabilities import feature_snapshot, flag_allowed

    assert feature_snapshot(None)["can_workflows"] is False
    assert flag_allowed({"flags_json": '{"can_workflows": true}'}, "can_workflows") is True


def _hook_body(**kw):
    import base64
    body = {"hook": "deploy", "source": "satellite:dev1", "idempotency_key": "c" * 32,
            "payload_b64": base64.b64encode(b'{"v": 1}').decode()}
    return {**body, **kw}


def test_hook_route_accepts_dedupes_and_validates(ctx):
    c, allowed, svc = ctx
    r = c.post("/workflows/events/hook", json=_hook_body())
    assert r.status_code == 202 and r.json()["duplicate"] is False
    assert c.post("/workflows/events/hook", json=_hook_body()).json()["duplicate"] is True
    ev = svc.store.pending_events()
    assert len(ev) == 1 and ev[0]["payload"]["body"] == {"v": 1}
    # non-JSON payloads are wrapped, never rejected
    import base64
    raw = base64.b64encode(b"plain text").decode()
    assert c.post("/workflows/events/hook", json=_hook_body(idempotency_key="d" * 32, payload_b64=raw)).status_code == 202
    for bad in (_hook_body(hook="Bad Name"), _hook_body(source="user:x"), _hook_body(idempotency_key="zz"),
                _hook_body(payload_b64="!!!")):
        assert c.post("/workflows/events/hook", json=bad).status_code == 422
    big = base64.b64encode(b"x" * (256 * 1024 + 1)).decode()
    assert c.post("/workflows/events/hook", json=_hook_body(idempotency_key="e" * 32, payload_b64=big)).status_code == 413
    allowed["on"] = False
    assert c.post("/workflows/events/hook", json=_hook_body(idempotency_key="f" * 32)).status_code == 403


def test_parse_and_render_roundtrip_for_the_visual_editor(ctx):
    c, allowed, _ = ctx
    r = c.post("/workflows/parse", json={"yaml": "# note\n" + WF}).json()
    assert r["ok"] and r["errors"] == []
    doc = r["doc"]
    assert [s["id"] for s in doc["stages"]] == ["a", "b"] and doc["triggers"] == [{"type": "webhook"}]
    doc["stages"].append({"id": "c", "type": "tool", "tool": "echo", "run_after": ["b"]})
    out = c.post("/workflows/render", json={"doc": doc}).json()
    assert out["errors"] == []
    assert out["yaml"].index("id: flow") < out["yaml"].index("stages:")  # key order kept
    again = c.post("/workflows/parse", json={"yaml": out["yaml"]}).json()
    assert [s["id"] for s in again["doc"]["stages"]] == ["a", "b", "c"]
    # an invalid-but-parseable manifest still opens in the canvas, with its problems listed
    bad = c.post("/workflows/parse", json={"yaml": "id: x\nstages:\n  - {id: a, type: tool}\n"}).json()
    assert bad["ok"] and bad["doc"]["stages"][0]["id"] == "a" and bad["errors"]
    # render reports validation errors too, instead of refusing
    assert c.post("/workflows/render", json={"doc": {"id": "x", "stages": []}}).json()["errors"]
    # non-mapping / broken YAML
    assert c.post("/workflows/parse", json={"yaml": "- a\n- b"}).json()["ok"] is False
    assert c.post("/workflows/parse", json={"yaml": "a: [unclosed"}).json()["ok"] is False
    allowed["on"] = False
    assert c.post("/workflows/parse", json={"yaml": WF}).status_code == 403
    assert c.post("/workflows/render", json={"doc": {}}).status_code == 403


def test_rotate_webhook_replaces_the_token(ctx):
    c, _, svc = ctx
    svc.save("flow", WF)
    svc.set_enabled("flow", True)
    old = c.get("/workflows/flow").json()["webhook_path"]
    new = c.post("/workflows/flow/webhook/rotate").json()["webhook_path"]
    assert new != old and c.get("/workflows/flow").json()["webhook_path"] == new
    assert svc.store.find_by_webhook_token(old.rsplit("/", 1)[1]) is None
    svc.save("plain", "id: plain\ntriggers: [{type: manual}]\nstages:\n  - {id: a, type: tool, tool: echo}\n")
    assert c.post("/workflows/plain/webhook/rotate").status_code == 409
    assert c.post("/workflows/missing/webhook/rotate").status_code in (404, 409)


async def test_run_accepts_a_sample_event_for_trigger_testing(ctx):
    c, _, svc = ctx
    seen = []

    async def tool_call(name, args):
        seen.append(args)
        return "ok"

    svc.executor.handlers["tool"] = __import__("platform_core.workflows.service", fromlist=["x"]).build_handlers(tool_call, None)["tool"]
    svc.save("ev", "id: ev\ntriggers: [{type: manual}]\nstages:\n  - {id: a, type: tool, tool: echo, args: {t: '${trigger.event.title}'}}\n")
    import asyncio
    r = c.post("/workflows/ev/run", json={"event": {"title": "Hello"}})
    assert r.status_code == 200
    for _ in range(50):
        if seen:
            break
        await asyncio.sleep(0.05)
    assert seen and seen[0] == {"t": "Hello"}


async def test_run_accepts_a_sample_webhook_body(ctx):
    c, _, svc = ctx
    seen = []

    async def tool_call(name, args):
        seen.append(args)
        return "ok"

    from platform_core.workflows.service import build_handlers

    svc.executor.handlers["tool"] = build_handlers(tool_call, None)["tool"]
    svc.save("wh", "id: wh\ntriggers: [{type: webhook}]\nstages:\n  - {id: a, type: tool, tool: echo, args: {t: '${trigger.body.title}'}}\n")
    import asyncio
    assert c.post("/workflows/wh/run", json={"body": {"title": "Hi"}}).status_code == 200
    for _ in range(50):
        if seen:
            break
        await asyncio.sleep(0.05)
    assert seen == [{"t": "Hi"}]


async def test_stage_test_endpoint_runs_a_single_stage(ctx):
    import asyncio

    c, _, svc = ctx
    wf = (
        "id: st\ntriggers: [{type: manual}]\nstages:\n"
        "  - {id: a, type: tool, tool: one, pin: {msg: canned}}\n"
        "  - {id: b, type: tool, run_after: [a], tool: two, args: {got: '${payload.outputs.a.msg}'}}\n"
    )
    svc.save("st", wf)
    r = c.post("/workflows/st/stages/b/test", json={})
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    for _ in range(50):
        states = svc.store.stage_states(run_id)
        if states.get("b", {}).get("status") == "COMPLETED":
            break
        await asyncio.sleep(0.05)
    assert states["b"]["status"] == "COMPLETED"
    assert states["b"]["output"] == {"result": "ok"}
    # a's pin was pre-seeded as the upstream output; nothing else ran
    assert states["a"]["output"] == {"msg": "canned"}
    assert set(states) == {"a", "b"}
    assert c.post("/workflows/st/stages/zz/test", json={}).status_code == 404
    assert c.post("/workflows/nope/stages/a/test", json={}).status_code == 404


async def test_run_status_exposes_the_trigger_data(ctx):
    c, _, svc = ctx
    svc.save("tr", "id: tr\ntriggers: [{type: manual}]\nstages:\n  - {id: a, type: tool, tool: echo}\n")
    rid = c.post("/workflows/tr/run", json={"input": {"q": 1}, "event": {"title": "Hi"}}).json()["run_id"]
    trig = c.get(f"/workflows/runs/{rid}").json()["trigger"]
    assert trig["event"] == {"title": "Hi"} and trig["input"] == {"q": 1}
    assert "depth" not in trig and "test" not in trig


def test_m365_event_route_accepts_dedupes_and_validates(ctx):
    c, allowed, svc = ctx
    body = {"event": "mail.received", "idempotency_key": "mail:" + "a" * 40, "payload": {"subject": "Hi"}}
    r = c.post("/workflows/events/m365", json=body)
    assert r.status_code == 202 and r.json()["duplicate"] is False
    assert c.post("/workflows/events/m365", json=body).json()["duplicate"] is True
    ev = svc.store.pending_events()
    assert len(ev) == 1 and ev[0]["kind"] == "m365.event" and ev[0]["payload"]["event"] == "mail.received"
    for bad in ({**body, "event": "drive.changed"}, {**body, "idempotency_key": "no spaces allowed"},
                {**body, "idempotency_key": "x" * 300}):
        assert c.post("/workflows/events/m365", json=bad).status_code == 422
    big = {**body, "idempotency_key": "mail:big", "payload": {"subject": "x" * 20000}}
    assert c.post("/workflows/events/m365", json=big).status_code == 413


def test_google_event_route_has_its_own_events_and_kind(ctx):
    c, _allowed, svc = ctx
    body = {"event": "mail.received", "idempotency_key": "mail:" + "b" * 40, "payload": {"subject": "Hi"}}
    assert c.post("/workflows/events/google", json=body).json() == {"ok": True, "duplicate": False}
    assert c.post("/workflows/events/google", json=body).json()["duplicate"] is True
    assert c.post("/workflows/events/m365", json=body).json()["duplicate"] is False  # separate key spaces
    assert [e["kind"] for e in svc.store.pending_events()] == ["google.event", "m365.event"]
    assert c.post("/workflows/events/google", json={**body, "event": "teams.message"}).status_code == 422
