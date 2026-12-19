# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""PUT /internal/connections: route-level (regression: a function-local ``Request`` import made
FastAPI treat ``request`` as a query parameter, so every push answered 422)."""

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from nexus_platform_worker import live_connections
from platform_core.connections import overlay


@pytest.fixture(autouse=True)
def _clean():
    overlay.set_managed({})
    yield
    overlay.set_managed({})


def _app() -> FastAPI:
    app = FastAPI()
    live_connections.register(app)
    return app


async def _put(app, body):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://w") as c:
        return await c.put("/internal/connections", json=body)


@pytest.mark.asyncio
async def test_push_sets_overlay_and_reports_diff(monkeypatch):
    calls = []

    async def fake_reload(request):
        calls.append(request)
        return {"tool_count": 4}

    monkeypatch.setattr("platform_core.server.routes.mcp.hot_reload", fake_reload)
    app = _app()
    r = await _put(app, {"servers": {"a": {"type": "mcp", "transport": "stdio", "command": ["x"]}}})
    assert r.status_code == 200, r.text
    assert r.json() == {"added": ["a"], "removed": [], "kept": [], "reloaded": True, "tool_count": 4}
    assert overlay.is_managed("a") and len(calls) == 1
    r = await _put(app, {"servers": {}})  # revoke everything
    assert r.json()["removed"] == ["a"] and not overlay.is_managed("a")


@pytest.mark.asyncio
async def test_reload_deferred_when_agent_not_ready(monkeypatch):
    async def not_ready(request):
        raise HTTPException(status_code=503, detail="agent or tool registry not available")

    monkeypatch.setattr("platform_core.server.routes.mcp.hot_reload", not_ready)
    r = await _put(_app(), {"servers": {"a": {"type": "mcp"}}})
    assert r.status_code == 200 and r.json()["reloaded"] is False and overlay.is_managed("a")
