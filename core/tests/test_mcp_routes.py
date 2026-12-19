# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""MCP management routes that do not need a configured manager."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_core.server.routes.mcp import router


def test_recommended_answers_even_without_a_manager():
    app = FastAPI()
    app.include_router(router)  # no app.state.mcp_manager on purpose
    c = TestClient(app)
    r = c.get("/mcp/recommended")
    assert r.status_code == 200
    recs = r.json()["recommended"]
    assert len(recs) == 20
    assert {"id", "name", "description", "host", "match"} <= set(recs[0])
    r2 = c.get("/mcp/servers")
    assert r2.status_code == 503  # the status route still requires a manager
