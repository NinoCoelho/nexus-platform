# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""POST /admin/models/{name}/test-tools: endpoints that accept `tools` and drop them."""

from __future__ import annotations

import json
from contextlib import aclosing

import httpx
import pytest
from conftest import make_config

from nexus_platform_server.app import create_app
from nexus_platform_server.standalone import harden

SECRET = "s" * 43
CALL = {"message": {"tool_calls": [{"function": {"name": "nexus_ping", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}
TEXT = {"message": {"content": "I have no tools"}, "finish_reason": "stop"}
CUT = {"message": {"content": ""}, "finish_reason": "length"}


async def _setup(tmp_path, handler):
    app = create_app(harden(make_config(tmp_path / "platform")))
    p = app.state.platform
    p.local_secret = SECRET
    p.upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    for pid in ("p1", "p2"):
        p.store.create_provider(provider_id=pid, name=pid, base_url="http://up/v1", api_key_env=None, local=True, enabled=True)
    p.store.upsert_model("m", "", "", "up-m", 0, 0, False, True, provider_id="p1")
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:18930")
    token = (await c.post("/auth/local/session", headers={"X-Nexus-Local-Secret": SECRET})).json()["token"]
    c.headers["Authorization"] = f"Bearer {token}"
    return c


async def _stored(c):
    admin = next(m for m in (await c.get("/admin/models")).json() if m["name"] == "m")
    user = next(m for m in (await c.get("/api/models")).json()["models"] if m["name"] == "m")
    assert admin["tools_ok"] == user["tools_ok"]
    return admin["tools_ok"]


@pytest.mark.parametrize("choice,expected", [(CALL, True), (TEXT, False)])
async def test_result_is_stored_and_survives_edits(tmp_path, choice, expected):
    seen = []

    def up(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [choice]})

    async with aclosing(await _setup(tmp_path, up)) as c:
        assert await _stored(c) is None
        r = await c.post("/admin/models/m/test-tools")
        assert r.status_code == 200 and r.json() == {"tools_ok": expected}
        assert seen[0]["model"] == "up-m" and seen[0]["tools"]
        await c.patch("/admin/models/m", json={"vision": True, "provider_id": "p1"})
        assert await _stored(c) is expected
        await c.patch("/admin/models/m", json={"provider_id": "p2"})
        assert await _stored(c) is None, "another upstream was never tested"


@pytest.mark.parametrize(
    "response,code",
    [
        (httpx.Response(500, text="boom"), "tool_test_upstream"),
        (httpx.Response(200, json={"choices": [CUT]}), "tool_test_inconclusive"),
        (httpx.Response(200, text="<html>"), "tool_test_inconclusive"),
        (None, "tool_test_unreachable"),
    ],
)
async def test_failures_store_nothing(tmp_path, response, code):
    def up(req):
        if response is None:
            raise httpx.ConnectError("down")
        return response

    async with aclosing(await _setup(tmp_path, up)) as c:
        r = await c.post("/admin/models/m/test-tools")
        assert r.status_code == 503 and r.json()["code"] == code  # 502 leaves as 503 (errors.edge_safe)
        assert await _stored(c) is None


async def test_needs_the_admin(tmp_path):
    async with aclosing(await _setup(tmp_path, lambda r: httpx.Response(200))) as c:
        del c.headers["Authorization"]
        assert (await c.post("/admin/models/m/test-tools")).status_code == 401
