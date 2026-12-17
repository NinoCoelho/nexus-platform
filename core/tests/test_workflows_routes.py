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
