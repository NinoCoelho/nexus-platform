# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""workflow_manage agent tool.

Create, validate, run and monitor workflows. Definitions are YAML files in the
vault (``workflows/<id>.yaml``); the tool never writes a definition that fails
``validate``. The service is resolved lazily (built inside the server lifespan).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from ..agent.llm import ToolSpec

WORKFLOW_MANAGE_TOOL = ToolSpec(
    name="workflow_manage",
    description=(
        "Create, validate, run and monitor workflows (DAGs of tool/agent/gate/"
        "branch/wait stages, stored as vault YAML at workflows/<id>.yaml). "
        "Always call validate before save; a definition that fails validation "
        "is rejected. Triggers: manual, cron, webhook, kanban, vault, flow, hook (satellite push), satellite (sensor). "
        "Actions: list | get | validate | save | delete | enable | disable | "
        "run | status | runs | resume. Read the 'workflow-builder' skill first."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list", "get", "validate", "save", "delete", "enable",
                         "disable", "run", "status", "runs", "resume"],
            },
            "id": {"type": "string", "description": "Workflow id (slug) — also the file name."},
            "yaml": {"type": "string", "description": "Full workflow YAML (validate/save)."},
            "run_id": {"type": "string", "description": "Run id (status/resume)."},
            "answer": {"type": "object", "description": "Answer for a paused gate (resume)."},
            "input": {"type": "object", "description": "Trigger payload for a manual run."},
        },
        "required": ["action"],
    },
)


async def handle_workflow_manage_tool(
    args: dict[str, Any], service_getter: Callable[[], Any] | None
) -> str:
    svc = service_getter() if service_getter else None
    if svc is None:
        return json.dumps({"ok": False, "error": "workflow_manage unavailable: service not initialised"})
    if not svc.allowed():
        return json.dumps({"ok": False, "error": "workflows are not enabled for your group (can_workflows)"})
    action = args.get("action")
    wid = args.get("id") or ""
    try:
        if action == "list":
            return json.dumps({"ok": True, "workflows": svc.list()})
        if action == "validate":
            errs = svc.validate(args.get("yaml") or "")
            return json.dumps({"ok": not errs, "errors": errs})
        if action == "save":
            wf = svc.save(wid, args.get("yaml") or "")
            return json.dumps({"ok": True, "id": wf.id, "stages": len(wf.stages),
                               "note": "saved but not active; call enable to activate triggers"})
        if action == "get":
            return json.dumps({"ok": True, "id": wid, "yaml": svc.get_text(wid),
                               "state": svc.store.get_state(wid)})
        if action == "delete":
            svc.delete(wid)
            return json.dumps({"ok": True})
        if action in ("enable", "disable"):
            st = svc.set_enabled(wid, action == "enable")
            out: dict[str, Any] = {"ok": True, "enabled": st["enabled"]}
            if st["webhook_token"]:
                out["webhook_path"] = f"/webhook/{st['webhook_token']}"
            return json.dumps(out)
        if action == "run":
            res = await svc.run(wid, {"type": "manual", "input": args.get("input") or {}})
            return json.dumps({"ok": True, **res})
        if action == "status":
            return json.dumps({"ok": True, **svc.status(args.get("run_id") or "")})
        if action == "runs":
            return json.dumps({"ok": True, "runs": svc.store.list_runs(wid or None)})
        if action == "resume":
            res = await svc.resume(args.get("run_id") or "", args.get("answer"))
            return json.dumps({"ok": True, **res})
        return json.dumps({"ok": False, "error": f"unknown action: {action!r}"})
    except Exception as exc:  # noqa: BLE001 — surface validation errors to the agent
        errors = getattr(exc, "errors", None)
        return json.dumps({"ok": False, "error": str(exc), **({"errors": errors} if errors else {})})
