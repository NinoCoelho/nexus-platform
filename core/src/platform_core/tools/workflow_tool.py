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

from .. import i18n
from ..agent.context import CURRENT_SESSION_ID, UNATTENDED
from ..agent.llm import ToolSpec
from ..connections import approval_grants
from ..connections.openapi_adapter import ask_yes_no
from ..workflows.service import CURRENT_RUN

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


_declined: set[str] = set()  # asked once and refused: do not nag on every save


async def _offer_auto(svc: Any, wid: str) -> dict[str, Any]:
    """Tell the user what the workflow changes and let THEM switch automatic execution on."""
    writes = svc.write_summary(wid)
    if not writes:
        return {}
    out: dict[str, Any] = {"changes_data": writes}
    if approval_grants.yolo(unattended=True):
        return {**out, "auto_execution": "on (YOLO for scheduled agents)"}
    if svc.auto_approved(wid):
        return {**out, "auto_execution": "on"}
    in_chat = CURRENT_SESSION_ID.get() and not UNATTENDED.get() and CURRENT_RUN.get() is None
    if in_chat and wid not in _declined:
        lang = i18n.current_language()
        lines = "\n".join(
            f"- {w['stage']}: " + (w["what"] if w["kind"] == "write" else i18n.t("approvals.maybe", lang, what=w["what"]))
            for w in writes[:20]
        )
        if await ask_yes_no(i18n.t("approvals.workflow_auto", lang, id=wid) + "\n" + lines):
            svc.set_auto_approve(wid, True)
            return {**out, "auto_execution": "on"}
        _declined.add(wid)
    return {**out, "auto_execution": "off: its data-changing steps will fail; the user can switch it on "
                                     "in the Workflows screen"}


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
                               "note": "saved but not active; call enable to activate triggers",
                               **await _offer_auto(svc, wid)})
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
            if action == "enable":
                out.update(await _offer_auto(svc, wid))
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
