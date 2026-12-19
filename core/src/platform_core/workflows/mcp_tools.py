# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Workflows as MCP tools (``expose: mcp``) for external MCP clients.

Three generic tools instead of one tool per workflow: the MCP bridge snapshots
its handler list at startup, so per-workflow tools would go stale the moment a
workflow is added or its flag flips. Exposure is decided on every call:

1. the server config opted in (``[mcp].server_expose`` contains ``"workflows"``),
2. the group allows workflows (``can_workflows``),
3. the workflow is valid, **enabled**, and declares ``expose: mcp``.

The bridge runs on its own thread/event loop, so every service call is
marshalled onto the main loop.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from ..mcp_chat import _McpToolHandler
from .model import Workflow
from .service import WorkflowService, leaf_outputs

_DEPS: dict[str, Any] = {}
_TERMINAL = {"COMPLETED", "FAILED"}
_MAX_WAIT_S = 300.0
_MAX_OUT = 8000


def wire_deps(get_service: Callable[[], WorkflowService | None], main_loop: asyncio.AbstractEventLoop) -> None:
    _DEPS["get_service"] = get_service
    _DEPS["main_loop"] = main_loop


async def _on_main(coro: Any) -> Any:
    """Run ``coro`` on the server's main loop; await it from the bridge loop."""
    loop = _DEPS["main_loop"]
    return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, loop))


def _service() -> WorkflowService:
    svc = _DEPS.get("get_service", lambda: None)()
    if svc is None:
        raise RuntimeError("workflow service is not running")
    if not svc.allowed():
        raise PermissionError("workflows are not enabled for this group")
    return svc


def _exposed(svc: WorkflowService, wid: str) -> Workflow:
    """Load ``wid`` only if it may be run over MCP right now."""
    try:
        wf, _ = svc.load(wid)
    except Exception:  # noqa: BLE001 — unknown/invalid look the same to the caller
        raise LookupError(f"no MCP-exposed workflow {wid!r}") from None
    if not (wf.expose_mcp and svc.store.get_state(wid)["enabled"]):
        raise LookupError(f"no MCP-exposed workflow {wid!r}")
    return wf


def _leaf_outputs(svc: WorkflowService, wf: Workflow, run_id: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for sid, out in leaf_outputs(svc.store, wf, run_id).items():
        text = json.dumps(out, ensure_ascii=False, default=str)
        result[sid] = text if len(text) <= _MAX_OUT else text[:_MAX_OUT] + "…[truncated]"
    return result


def _status_payload(svc: WorkflowService, wf: Workflow, run_id: str) -> dict[str, Any]:
    st = svc.status(run_id)
    out: dict[str, Any] = {
        "ok": True, "run_id": run_id, "workflow": wf.id, "status": st["status"],
        "stages": {k: v["status"] for k, v in st["stages"].items()},
    }
    if st["status"] == "COMPLETED":
        out["result"] = _leaf_outputs(svc, wf, run_id)
    for sid, v in st["stages"].items():
        if v["status"] == "FAILED":
            out["error"] = f"{sid}: {v['error']}"
    return out


async def _list(_args: dict[str, Any]) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        svc = _service()
        items = []
        for it in svc.list():
            if not (it["enabled"] and it.get("valid")):
                continue
            wf, _ = svc.load(it["id"])
            if wf.expose_mcp:
                items.append({"id": wf.id, "name": wf.name or wf.id, "description": wf.description})
        return {"ok": True, "workflows": items}

    return await _on_main(go())


async def _run(args: dict[str, Any]) -> dict[str, Any]:
    wid = str(args.get("id") or "")
    wait = bool(args.get("wait", False))
    timeout = min(float(args.get("timeout_s", 60)), _MAX_WAIT_S)
    payload = args.get("input") if isinstance(args.get("input"), dict) else {}

    async def go() -> dict[str, Any]:
        svc = _service()
        wf = _exposed(svc, wid)
        res = await svc.run(wid, {"type": "mcp", "input": payload})
        run_id = res["run_id"]
        if wait:
            deadline = asyncio.get_running_loop().time() + timeout
            while asyncio.get_running_loop().time() < deadline:
                if svc.status(run_id)["status"] in _TERMINAL | {"PAUSED"}:
                    break
                await asyncio.sleep(0.25)
        return _status_payload(svc, wf, run_id)

    return await _on_main(go())


async def _status(args: dict[str, Any]) -> dict[str, Any]:
    run_id = str(args.get("run_id") or "")

    async def go() -> dict[str, Any]:
        svc = _service()
        run = svc.store.get_run(run_id)
        if run is None:
            raise LookupError(f"unknown run {run_id!r}")
        wf = _exposed(svc, run["workflow_id"])  # runs of non-exposed workflows are invisible
        return _status_payload(svc, wf, run_id)

    return await _on_main(go())


def _wrap(fn: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
    async def inner(args: dict[str, Any]) -> str:
        try:
            return json.dumps(await fn(args), ensure_ascii=False)
        except (LookupError, PermissionError, RuntimeError) as e:
            return json.dumps({"ok": False, "error": str(e)})

    return inner


NEXUS_WORKFLOW_TOOLS = [
    _McpToolHandler(
        name="nexus_workflow_list",
        description="List the Nexus workflows that are active and exposed to MCP clients.",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
        fn=_wrap(_list),
    ),
    _McpToolHandler(
        name="nexus_workflow_run",
        description=(
            "Run an exposed Nexus workflow by id with an optional input object. "
            "wait:true blocks up to timeout_s (max 300) and returns the result; "
            "otherwise returns a run_id to poll with nexus_workflow_status. "
            "A run can pause at an approval gate that only the Nexus owner can answer."
        ),
        parameters={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Workflow id from nexus_workflow_list."},
                "input": {"type": "object", "description": "Input available to stages as trigger.input."},
                "wait": {"type": "boolean", "description": "Wait for completion (default false)."},
                "timeout_s": {"type": "number", "description": "Max seconds to wait (default 60)."},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        fn=_wrap(_run),
    ),
    _McpToolHandler(
        name="nexus_workflow_status",
        description="Status (and result when completed) of a run started with nexus_workflow_run.",
        parameters={
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
        fn=_wrap(_status),
    ),
]
