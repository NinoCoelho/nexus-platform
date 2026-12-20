# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Gateway: the personal-MCP guard must not be bypassable with dot segments."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from nexus_platform_server import proxy


@pytest.mark.parametrize(
    "path",
    ["../mcp/config", "x/../mcp/config", "mcp/./config", "/mcp/config", "mcp//config", "a\\b"],
)
def test_ambiguous_paths_are_detected(path):
    assert proxy._path_is_ambiguous(path)


@pytest.mark.parametrize("path", ["", "sessions", "mcp/config", "sessions/abc/", "vault/a.b/c"])
def test_normal_paths_are_accepted(path):
    assert not proxy._path_is_ambiguous(path)


def _app(upstream_paths: list) -> FastAPI:
    def handler(request: httpx.Request) -> httpx.Response:
        upstream_paths.append(request.url.path)
        return httpx.Response(200, json={})

    handle = SimpleNamespace(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://w"),
        active_streams=0,
    )

    class _Sup:
        async def ensure(self, user_id):
            return handle

        def touch(self, h):
            pass

    plan = {"flags": {}}
    app = FastAPI()
    app.include_router(proxy.router)
    app.state.platform = SimpleNamespace(
        auth=SimpleNamespace(
            principal_from_bearer=lambda r: SimpleNamespace(user_id="u1", role="user")
        ),
        supervisor=_Sup(),
        store=SimpleNamespace(
            get_user=lambda uid: {"id": uid, "plan_id": "p"}, get_plan=lambda pid: plan
        ),
    )
    return app


@pytest.mark.parametrize("url", ["/api/mcp/config", "/api/%2e%2e/mcp/config", "/api/%2e/mcp/config"])
async def test_plain_user_cannot_reach_mcp_config(url):
    upstream: list = []
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(upstream)), base_url="http://t"
    ) as c:
        resp = await c.post(url, json={})
    assert resp.status_code in (400, 403)
    assert upstream == []
