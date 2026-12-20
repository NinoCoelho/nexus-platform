# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""GET /plans/plan: fresh plan state for the web card (plan-resume-feedback)."""

from __future__ import annotations

from pathlib import Path

import pytest

import platform_core.vault as vault_module
from platform_core import vault_plans as vp

PHASES = [
    {"name": "Discover", "gate": "auto", "steps": ["a"], "exit_check": "known"},
    {"name": "Act", "gate": "user", "steps": ["c"], "exit_check": "done"},
]

STEP_STATUSES = ("open", "done", "skipped", "failed")


@pytest.fixture
def vault(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "vault"
    root.mkdir()
    monkeypatch.setattr(vault_module, "_VAULT_ROOT", root)
    return root


def _client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from platform_core.server.routes.plans import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_get_plan_route_ok(vault):
    c = _client()
    path, plan = vp.create_plan("Route", "c", PHASES, "sess")
    vp.set_status(plan, "executing")
    vp.write_plan(path, plan)
    r = c.get("/plans/plan", params={"path": path})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["path"] == path
    # shape parseable by parsePlanResult (web/src/components/chat/planModel.ts)
    p = body["plan"]
    assert p["title"] == "Route" and p["status"] == "executing"
    assert isinstance(p["current_phase"], int) and isinstance(p["log"], list)
    ph = p["phases"][0]
    assert ph["name"] == "Discover" and ph["gate"] == "auto"
    assert isinstance(ph["exit_check"], str)
    s = ph["steps"][0]
    assert s["id"] == "1.1" and s["text"] == "a" and s["status"] in STEP_STATUSES


def test_get_plan_route_not_found(vault):
    c = _client()
    assert c.get("/plans/plan", params={"path": "plans/none.md"}).status_code == 404


def test_get_plan_route_bad_path(vault):
    c = _client()
    assert c.get("/plans/plan", params={"path": "plans/../x.md"}).status_code == 400
    assert c.get("/plans/plan", params={"path": "notes/x.md"}).status_code == 400
