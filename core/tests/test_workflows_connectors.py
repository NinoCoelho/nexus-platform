# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Connector + trigger catalogs, `$NAME` secrets at execution, run outputs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_core.server.routes.workflows import router
from platform_core.workflows import WorkflowStore
from platform_core.workflows.connectors import build_catalog, is_mutating
from platform_core.workflows.model import PLANNED_TRIGGER_TYPES, TRIGGER_TYPES, load_yaml
from platform_core.workflows.service import DENIED_TOOLS, WorkflowService
from platform_core.workflows.triggers_catalog import TRIGGERS

SCHEMA = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}


def mcp_handler(ns: str, tool: str, params=None):
    return SimpleNamespace(
        namespace=ns, meta=None,
        tool=SimpleNamespace(name=f"{ns}__{tool}", description=f"{tool} desc", parameters=params or SCHEMA),
    )


def actions(cat, cid):
    return {a["id"]: a for c in cat["connectors"] if c["id"] == cid for a in c["actions"]}


def test_catalog_hides_denied_tools_and_groups_the_rest():
    tools = [(n, "d", SCHEMA) for n in DENIED_TOOLS] + [
        ("vault_read", "read", SCHEMA), ("vault_write", "write", SCHEMA), ("kanban_move", "m", SCHEMA), ("weird", "w", {})]
    cat = build_catalog(tools)
    ids = {c["id"] for c in cat["connectors"]}
    assert {"agent", "gate", "wait", "branch", "subflow", "vault", "kanban", "tools"} <= ids
    every = {a["id"] for c in cat["connectors"] for a in c["actions"]}
    assert not (DENIED_TOOLS & every)
    v = actions(cat, "vault")
    assert v["vault_read"]["schema"] == SCHEMA and v["vault_read"]["mutating"] is False
    assert v["vault_write"]["mutating"] is True and v["vault_write"]["binding"] == {"type": "tool", "tool": "vault_write"}


def test_mcp_server_becomes_a_connector_even_when_disconnected():
    cat = build_catalog([], [mcp_handler("slack", "post_message")], {"slack": True, "notion": False})
    slack = actions(cat, "mcp:slack")["post_message"]
    assert slack["binding"] == {"type": "mcp_tool", "server": "slack", "tool": "post_message"}
    assert slack["schema"] == SCHEMA and slack["mutating"] is True
    notion = next(c for c in cat["connectors"] if c["id"] == "mcp:notion")
    assert notion["connected"] is False and notion["actions"] == []
    # an MCP tool is listed under its server only, never as an agent tool
    assert "slack__post_message" not in {a["id"] for c in cat["connectors"] if c["kind"] == "tool" for a in c["actions"]}


def test_mutating_is_conservative():
    assert not is_mutating("vault_read") and not is_mutating("search_notes")
    assert is_mutating("send_email") and is_mutating("delete_file")
    assert not is_mutating("anything", {"readOnlyHint": True})


def test_trigger_catalog_matches_the_validator():
    assert set(TRIGGERS) == TRIGGER_TYPES and not (set(TRIGGERS) & PLANNED_TRIGGER_TYPES)
    # a config built from the catalog's own sample keys passes validation
    cfgs = {
        "cron": {"schedule": "0 9 * * *"}, "kanban": {"board": "b.md", "event": "moved"},
        "vault": {"path": "inbox/*.md"}, "flow": {"workflow": "other", "on": "failed"},
        "hook": {"hook": "deploy"}, "satellite": {"sensor": "disk", "state": "fired"},
    }
    for t, cfg in cfgs.items():
        props = set(TRIGGERS[t]["config_schema"]["properties"])
        assert set(cfg) <= props, (t, set(cfg) - props)
        wf = load_yaml(f"id: x\ntriggers: [{{type: {t}, " + ", ".join(f"{k}: '{v}'" for k, v in cfg.items()) + "}]\nstages:\n  - {id: a, type: tool, tool: echo}\n")
        assert wf.triggers[0].type == t
    for t, d in TRIGGERS.items():
        req = d["config_schema"]["required"]
        assert set(req) <= set(d["config_schema"]["properties"]), t


@pytest.fixture
def env(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    calls: list[tuple[str, dict]] = []

    async def tool_call(name, args):
        calls.append((name, args))
        return f"ok:{name}"

    store = WorkflowStore(tmp_path / "wf.db")
    svc = WorkflowService(store, lambda: vault, tool_call=tool_call)
    app = FastAPI()
    app.include_router(router)
    app.state.workflow_service = svc
    tools = {"vault_read": SimpleNamespace(tool=SimpleNamespace(description="read", parameters=SCHEMA)),
             "terminal": SimpleNamespace(tool=SimpleNamespace(description="x", parameters={}))}
    app.state.agent = SimpleNamespace(_loom=SimpleNamespace(_tools=SimpleNamespace(_handlers=tools)))
    app.state.mcp_manager = SimpleNamespace(
        server_names=["slack"], is_connected=lambda n: True, _cached_handlers=[mcp_handler("slack", "post")])
    yield TestClient(app), svc, calls
    store.close()


def test_routes_serve_both_catalogs(env):
    c, *_ = env
    cat = c.get("/workflows/connectors").json()
    assert "vault_read" in actions(cat, "vault") and "terminal" not in {a["id"] for x in cat["connectors"] for a in x["actions"]}
    assert actions(cat, "mcp:slack")["post"]["schema"] == SCHEMA
    trig = c.get("/workflows/triggers/catalog").json()["triggers"]
    assert trig["kanban"]["config_schema"]["properties"]["board"]["x-widget"] == "board"


async def test_secret_placeholder_resolved_only_from_the_authored_template(env, monkeypatch):
    c, svc, calls = env
    monkeypatch.setenv("MY_TOKEN", "s3cr3t")
    svc.save("sec", "id: sec\ntriggers: [{type: manual}]\nstages:\n"
             "  - {id: a, type: tool, tool: http_call, args: {auth: '$MY_TOKEN', data: '${trigger.input.x}'}}\n")
    # the YAML keeps the placeholder; the secret never lands in the definition
    assert "s3cr3t" not in svc.get_text("sec")
    res = await svc.run("sec", {"type": "manual", "input": {"x": "$MY_TOKEN"}}, wait=True)
    assert res["status"] == "COMPLETED"
    args = calls[0][1]
    assert args["auth"] == "s3cr3t"          # authored placeholder resolved at execution
    assert args["data"] == "$MY_TOKEN"        # untrusted payload text is NOT resolved


async def test_run_status_includes_truncated_stage_outputs(env):
    c, svc, _ = env
    svc.save("o", "id: o\ntriggers: [{type: manual}]\nstages:\n  - {id: a, type: tool, tool: echo}\n")
    res = await svc.run("o", {"type": "manual", "input": {}}, wait=True)
    st = c.get(f"/workflows/runs/{res['run_id']}").json()
    assert st["stages"]["a"]["output"] == {"result": "ok:echo"}


def test_editor_layout_key_is_tolerated_and_roundtrips_through_load():
    wf = load_yaml("id: x\nlayout: {a: {x: 10, y: 20}}\ntriggers: [{type: manual}]\nstages:\n  - {id: a, type: tool, tool: echo}\n")
    assert wf.id == "x" and [s.id for s in wf.stages] == ["a"]


def test_recommended_mcp_is_curated_and_deduplicated():
    from platform_core.workflows.connectors import build_catalog

    recs = build_catalog([])["recommended_mcp"]
    assert len(recs) == 20
    ids = [r["id"] for r in recs]
    assert len(set(ids)) == len(ids)
    for r in recs:
        assert r["name"] and r["description"] and r["host"] and r["match"]
        assert "password" not in str(r).lower() and "token" not in r["id"]
