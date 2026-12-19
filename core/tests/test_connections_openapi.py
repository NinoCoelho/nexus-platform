# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""REST API connections: spec → tools, request building, auth, safety defaults."""

from __future__ import annotations

import json

import httpx
import pytest

from platform_core.connections import openapi_adapter as oa
from platform_core.connections import overlay
from platform_core.mcp_lifecycle import NexusMcpManager, build_mcp_manager
from platform_core.config_file import NexusConfig

SPEC = {
    "openapi": "3.0.0",
    "servers": [{"url": "https://api.example.com/v1"}],
    "components": {"schemas": {"Pet": {"type": "object", "properties": {"name": {"type": "string"}}}}},
    "paths": {
        "/pets": {
            "get": {"operationId": "listPets", "summary": "List pets",
                    "parameters": [{"name": "limit", "in": "query", "schema": {"type": "integer"}}]},
            "post": {"operationId": "createPet", "summary": "Create",
                     "requestBody": {"required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}}}},
        },
        "/pets/{petId}": {
            "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "string"}}],
            "get": {"operationId": "get__Pet", "summary": "One pet"},
            "delete": {"operationId": "deletePet"},
        },
    },
}


@pytest.fixture(autouse=True)
def _clean():
    overlay.set_managed({})
    yield
    overlay.set_managed({})


def test_parse_spec_ops_base_and_refs():
    ops, base = oa.parse_spec(SPEC)
    by = {o.id: o for o in ops}
    assert base == "https://api.example.com/v1"
    assert set(by) == {"listPets", "createPet", "get_Pet", "deletePet"}  # '__' never survives in a tool name
    assert by["get_Pet"].params[0]["in"] == "path" and by["get_Pet"].params[0]["required"]
    assert by["createPet"].body_schema["properties"]["name"] == {"type": "string"}  # $ref resolved
    assert by["listPets"].read_only and not by["createPet"].read_only


def test_default_selection_is_read_only_only():
    ops, _ = oa.parse_spec(SPEC)
    assert {o.id for o in oa.select_operations(ops, None)} == {"listPets", "get_Pet"}
    assert {o.id for o in oa.select_operations(ops, ["createPet"])} == {"createPet"}  # explicit opt-in


def test_tool_schema_flattens_params_and_body():
    ops, _ = oa.parse_spec(SPEC)
    sch = oa.tool_schema({o.id: o for o in ops}["createPet"])
    assert sch["required"] == ["body"] and "name" in sch["properties"]["body"]["properties"]
    assert "[changes data]" in oa.tool_description({o.id: o for o in ops}["createPet"])


def test_path_param_cannot_change_host():
    ops, base = oa.parse_spec(SPEC)
    c = oa.ApiClient("pets", {}, ops, base)
    op = c.ops["get_Pet"]
    url, q, h, body = c.build(op, {"petId": "../../evil.com/x?y=1#"})
    assert url.startswith("https://api.example.com/v1/pets/") and "evil.com/x" not in url.split("/pets/")[0]
    assert "/" not in url.split("/pets/", 1)[1] and "?" not in url and "#" not in url
    with pytest.raises(ValueError):
        c.build(op, {})


async def test_call_applies_auth_and_truncates(monkeypatch):
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["auth"] = req.headers.get("authorization")
        seen["key"] = req.headers.get("x-api-key")
        seen["url"] = str(req.url)
        return httpx.Response(200, text="x" * 20000)

    ops, base = oa.parse_spec(SPEC)
    c = oa.ApiClient("pets", {"auth": {"type": "bearer"}, "auth_params": {"token": "T0K"}}, ops, base)
    c._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = json.loads(await c.call("listPets", {"limit": 3}))
    assert seen["auth"] == "Bearer T0K" and seen["url"].endswith("/pets?limit=3")
    assert out["ok"] and out["body"].endswith("…[truncated]") and len(out["body"]) < 8100
    c2 = oa.ApiClient("pets", {"auth": {"type": "header", "name": "X-API-Key"}, "auth_params": {"api_key": "K"}}, ops, base)
    c2._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await c2.call("listPets", {})
    assert seen["key"] == "K"
    bad = json.loads(await c.call("get_Pet", {}))
    assert bad["ok"] is False and "petId" in bad["error"]


async def test_manager_exposes_api_handlers_as_mcp_tools():
    overlay.set_managed({"pets": {"type": "api", "spec": json.dumps(SPEC), "allow": ["listPets", "createPet"]}})
    mgr = build_mcp_manager(NexusConfig())
    assert isinstance(mgr, NexusMcpManager) and "pets" in mgr.server_names
    await mgr.__aenter__()
    try:
        assert mgr.is_connected("pets") and "pets" in mgr.connected_servers
        hs = await mgr.all_tool_handlers()
        names = {h.tool.name for h in hs}
        assert names == {"pets__listPets", "pets__createPet"}
        h = next(h for h in hs if h.tool.name == "pets__createPet")
        assert h.namespace == "pets" and h.meta["readOnlyHint"] is False
    finally:
        await mgr.__aexit__(None, None, None)


async def test_broken_api_does_not_break_manager():
    overlay.set_managed({"bad": {"type": "api", "spec": "not a spec at all {"}})
    mgr = build_mcp_manager(NexusConfig())
    await mgr.__aenter__()
    assert not mgr.is_connected("bad") and await mgr.all_tool_handlers() == []
    await mgr.__aexit__(None, None, None)


def test_manual_operations():
    ops = oa.manual_operations([{"method": "GET", "path": "/items/{id}", "id": "getItem", "description": "x"}])
    assert ops[0].params[0] == {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}, "description": ""}
    with pytest.raises(oa.ApiConnectionError):
        oa.manual_operations([{"method": "GET", "path": "no-slash"}])


# --- shared read-only policy + approval ------------------------------------------------


async def test_plan_mode_allows_admin_read_only_api_tools_only():
    from platform_core.agent import mode_policy

    overlay.set_managed({"pets": {"type": "api", "spec": json.dumps(SPEC), "allow": ["listPets", "createPet"]}})
    mgr = build_mcp_manager(NexusConfig())
    await mgr.__aenter__()
    try:
        hs = {h.tool.name: h for h in await mgr.all_tool_handlers()}
        assert mode_policy.allows("pets__listPets", {}, hs["pets__listPets"]) is True  # GET → read-only
        assert mode_policy.allows("pets__createPet", {}, hs["pets__createPet"]) is False  # POST → denied
        assert mode_policy.advertisable("pets__createPet", hs["pets__createPet"]) is False
    finally:
        await mgr.__aexit__(None, None, None)


def test_mcp_tool_read_only_needs_admin_attestation():
    overlay.set_managed({"gh": {"type": "mcp", "transport": "streamable-http", "url": "https://x/mcp",
                                "read_only_tools": ["list_issues"]}})
    assert overlay.admin_read_only("gh", "list_issues", {"readOnlyHint": False}) is True
    assert overlay.admin_read_only("gh", "delete_repo", {"readOnlyHint": True}) is False  # server hint ignored
    assert overlay.admin_read_only("personal", "list_issues", None) is False


class _Ask:
    def __init__(self, answer, timed_out=False):
        self.answer, self.timed_out, self.calls = answer, timed_out, []

    async def invoke(self, args):
        self.calls.append(args)
        return type("R", (), {"answer": self.answer, "timed_out": self.timed_out})()


async def test_mutating_call_asks_and_fails_closed():
    sent = []

    def handler(req: httpx.Request) -> httpx.Response:
        sent.append(req)
        return httpx.Response(201, json={"id": 1})

    ops, base = oa.parse_spec(SPEC)
    c = oa.ApiClient("pets", {}, ops, base)
    c._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        oa.set_approver(None)
        r = json.loads(await c.call("createPet", {"body": {"name": "x"}}))
        assert r["ok"] is False and "approval" in r["error"] and not sent  # no channel → refused
        ask = _Ask("No")
        oa.set_approver(ask)
        r = json.loads(await c.call("createPet", {"body": {"name": "x"}}))
        assert "declined" in r["error"] and not sent
        assert "POST https://api.example.com/v1/pets" in ask.calls[0]["prompt"]
        oa.set_approver(_Ask("Yes"))
        assert json.loads(await c.call("createPet", {"body": {"name": "x"}}))["ok"] is True and len(sent) == 1
        # reads never ask; admin can switch confirmation off for unattended workflows
        ask2 = _Ask("No")
        oa.set_approver(ask2)
        assert json.loads(await c.call("listPets", {}))["ok"] is True and not ask2.calls
        c2 = oa.ApiClient("pets", {"confirm_mutating": False}, ops, base)
        c2._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        assert json.loads(await c2.call("deletePet", {}))["ok"] is False  # no petId → arg error, still no prompt
        assert not ask2.calls
    finally:
        oa.set_approver(None)


async def test_oauth2_client_credentials_token_cached():
    calls = {"token": 0, "auth": []}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/oauth/token":
            calls["token"] += 1
            return httpx.Response(200, json={"access_token": "AT", "expires_in": 3600})
        calls["auth"].append(req.headers.get("authorization"))
        return httpx.Response(200, json={})

    ops, base = oa.parse_spec(SPEC)
    cfg = {"auth": {"type": "oauth2_client", "token_url": "https://auth.example/oauth/token", "client_id": "cid"},
           "auth_params": {"client_secret": "shh"}}
    c = oa.ApiClient("pets", cfg, ops, base)
    c._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await c.call("listPets", {})
    await c.call("listPets", {})
    assert calls["token"] == 1 and calls["auth"] == ["Bearer AT", "Bearer AT"]


async def test_discover_spec_probes_usual_paths(monkeypatch):
    seen = []

    async def fake_fetch(url, headers=None, timeout=20.0):
        seen.append(url)
        if url == "https://api.example.com/v1/swagger.json":
            return SPEC
        raise oa.ApiConnectionError("nope")

    monkeypatch.setattr(oa, "fetch_spec", fake_fetch)
    url, spec = await oa.discover_spec("https://api.example.com/v1/")
    assert url == "https://api.example.com/v1/swagger.json" and spec is SPEC
    assert seen[0] == "https://api.example.com/v1/openapi.json"

    async def none(url, headers=None, timeout=20.0):
        raise oa.ApiConnectionError("nope")

    monkeypatch.setattr(oa, "fetch_spec", none)
    with pytest.raises(oa.ApiConnectionError):
        await oa.discover_spec("https://api.example.com")
