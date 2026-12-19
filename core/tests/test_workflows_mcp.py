# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""mcp_tool stage + workflows exposed as MCP tools (cross-loop, as in production)."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest

from platform_core.workflows import ManifestError, WorkflowStore, load_yaml
from platform_core.workflows import mcp_tools
from platform_core.workflows.service import WorkflowService

EXPOSED = """
id: pub
name: Public flow
description: Does a thing
expose: mcp
stages:
  - {id: fetch, type: mcp_tool, server: srv, tool: lookup, args: {q: '${trigger.input.q}'}}
  - {id: shape, type: tool, tool: echo, run_after: [fetch], args: {v: '${payload.outputs.fetch.result}'}}
"""
PRIVATE = "id: priv\nstages:\n  - {id: s, type: tool, tool: echo}\n"


def test_expose_and_mcp_trigger_validation():
    with pytest.raises(ManifestError, match="expose must be 'mcp'"):
        load_yaml(PRIVATE.replace("stages:", "expose: http\nstages:"))
    with pytest.raises(ManifestError, match="expose: mcp"):
        load_yaml("id: w\ntriggers: [{type: mcp}]\nstages:\n  - {id: s, type: tool, tool: x}\n")
    assert load_yaml(EXPOSED).expose_mcp


@pytest.fixture
def server(tmp_path, monkeypatch):
    """Service on its own 'main loop' thread; handlers are called from the test loop."""
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    seen: list[tuple] = []
    state = {"allowed": True}

    async def tool_call(name, args):
        seen.append(("tool", name, args))
        return f"echo:{args}"

    async def mcp_call(server, tool, args):
        seen.append(("mcp", server, tool, args))
        return "found-it"

    store = WorkflowStore(tmp_path / "wf.db")
    svc = WorkflowService(store, lambda: vault, tool_call=tool_call, mcp_call=mcp_call,
                          allowed=lambda: state["allowed"])
    mcp_tools.wire_deps(lambda: svc, loop)
    yield svc, seen, state
    loop.call_soon_threadsafe(loop.stop)
    store.close()


def tool(name):
    return next(h for h in mcp_tools.NEXUS_WORKFLOW_TOOLS if h.tool.name == name)


async def call(name, args=None):
    return json.loads((await tool(name).invoke(args or {})).text)


async def test_mcp_tool_stage_runs_through_service(server):
    svc, seen, _ = server
    svc.save("pub", EXPOSED)
    res = await svc.run("pub", {"type": "manual", "input": {"q": "abc"}}, wait=True)
    assert res["status"] == "COMPLETED"
    assert seen[0] == ("mcp", "srv", "lookup", {"q": "abc"})
    assert seen[1][:2] == ("tool", "echo")


async def test_list_shows_only_enabled_and_exposed(server):
    svc, *_ = server
    svc.save("pub", EXPOSED)
    svc.save("priv", PRIVATE)
    assert (await call("nexus_workflow_list"))["workflows"] == []  # nothing enabled yet
    svc.set_enabled("pub", True)
    svc.set_enabled("priv", True)
    out = await call("nexus_workflow_list")
    assert out["workflows"] == [{"id": "pub", "name": "Public flow", "description": "Does a thing"}]


async def test_run_wait_returns_leaf_result_only(server):
    svc, *_ = server
    svc.save("pub", EXPOSED)
    svc.set_enabled("pub", True)
    out = await call("nexus_workflow_run", {"id": "pub", "input": {"q": "x"}, "wait": True})
    assert out["status"] == "COMPLETED"
    assert list(out["result"]) == ["shape"]  # leaf stage only, intermediate "fetch" stays internal
    st = await call("nexus_workflow_status", {"run_id": out["run_id"]})
    assert st["status"] == "COMPLETED"


async def test_unexposed_disabled_and_unknown_are_indistinguishable(server):
    svc, seen, _ = server
    svc.save("pub", EXPOSED)
    svc.save("priv", PRIVATE)
    svc.set_enabled("priv", True)
    for wid in ("pub", "priv", "nope"):  # pub is exposed but not enabled
        out = await call("nexus_workflow_run", {"id": wid})
        assert out["ok"] is False and "no MCP-exposed workflow" in out["error"]
    assert seen == []
    res = await svc.run("priv", wait=True)  # a run of a non-exposed workflow is invisible too
    out = await call("nexus_workflow_status", {"run_id": res["run_id"]})
    assert out["ok"] is False


async def test_group_permission_blocks_mcp(server):
    svc, seen, state = server
    svc.save("pub", EXPOSED)
    svc.set_enabled("pub", True)
    state["allowed"] = False
    out = await call("nexus_workflow_run", {"id": "pub", "wait": True})
    assert out["ok"] is False and "not enabled for this group" in out["error"]
    assert seen == []
