# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Plan agent tool: ``plan``.

Plans are markdown files in the vault (``plans/<yyyy-mm-dd>-<slug>.md``). The
model never edits the markdown by hand: this tool rewrites the file, so
checkboxes cannot get corrupted and every mutation is logged under ``## Log``.
"""

from __future__ import annotations

import json
from typing import Any

from .. import vault_plans as vp
from ..agent.context import CURRENT_SESSION_ID
from ..agent.llm import ToolSpec
from .history_recall_tool import get_session_store

PLAN_TOOL = ToolSpec(
    name="plan",
    description=(
        "Create and track a phased plan stored as a markdown checklist in the vault "
        "(plans/<date>-<slug>.md). Never edit plan files by hand; use this tool.\n"
        "Actions: create, revise, update_step, advance_phase, approve_phase, set_status, get_active, get.\n"
        "- create: title, context, phases=[{name, gate: auto|user, steps:[str], exit_check}]. "
        "Start a new phase before any irreversible/outward-facing step (gate=user), when later "
        "steps depend on findings, at user decisions, beyond ~7 steps, or when switching system.\n"
        "- revise: rewrites the SAME draft plan (keeps its path) with new title/context/phases (any subset; "
        "phases replaces all phases, same shape as create). Only while status=draft. `path` defaults to the active plan.\n"
        "- update_step: step ('1.1'), status (done|skipped|failed|open), note.\n"
        "- advance_phase: moves to the next phase; refused while the current phase has open "
        "steps unless force=true. Finishing the last phase marks the plan done.\n"
        "  A phase with gate=user can only be entered after the user approved it: ask via ask_user "
        "kind=choice (Continue/Stop); only if they chose Continue call approve_phase, then advance_phase. "
        "advance_phase refuses otherwise, even with force.\n"
        "- approve_phase: records the user's approval of the next phase; refused unless the user answered "
        "a (non-Stop) ask_user kind=choice in this session in the last 30 minutes.\n"
        "- set_status: status (draft|approved|executing|done|abandoned), note.\n"
        "- get_active: the current session's open plan. get: a plan by path/id.\n"
        "`path` is optional for update_step/advance_phase/set_status (defaults to the active plan)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "revise", "update_step", "advance_phase", "approve_phase", "set_status", "get_active", "get"],
                "description": "Action to perform.",
            },
            "path": {
                "type": "string",
                "description": "Plan path ('plans/2026-12-17-x.md') or plan id. Defaults to the active plan.",
            },
            "title": {"type": "string", "description": "Plan title (create/revise)."},
            "context": {"type": "string", "description": "Why and expected outcome (create/revise)."},
            "phases": {
                "type": "array",
                "description": "Phases for create/revise, in order.",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "gate": {"type": "string", "enum": ["auto", "user"]},
                        "steps": {"type": "array", "items": {"type": "string"}},
                        "exit_check": {"type": "string", "description": "How to verify the phase is complete."},
                    },
                    "required": ["name", "steps"],
                },
            },
            "step": {"type": "string", "description": "Step id such as '1.2' (update_step)."},
            "status": {
                "type": "string",
                "enum": ["open", "done", "skipped", "failed",
                         "draft", "approved", "executing", "abandoned"],
                "description": "update_step: open|done|skipped|failed. set_status: draft|approved|executing|done|abandoned.",
            },
            "note": {"type": "string", "description": "Short note recorded in the plan log."},
            "force": {"type": "boolean", "description": "advance_phase: advance even with open steps."},
        },
        "required": ["action"],
    },
)


def _sid() -> str:
    try:
        return CURRENT_SESSION_ID.get() or ""
    except LookupError:
        return ""


def _out(path: str, plan: vp.Plan, **extra: Any) -> str:
    return json.dumps({"ok": True, "path": path, "plan": plan.to_dict(), **extra})


def _target(args: dict[str, Any]) -> tuple[str, vp.Plan]:
    ref = (args.get("path") or "").strip()
    if ref:
        path = vp.resolve_path(ref)
        return path, vp.read_plan(path)
    found = vp.active_plan(_sid())
    if not found:
        raise ValueError("no active plan for this session; pass `path` or use action=create")
    return found


_APPROVAL_WINDOW_MIN = 30
_NEGATIVE = frozenset({
    "stop", "parar", "pare", "cancel", "cancelar", "abort", "abortar", "no", "nao",
    "não", "n", "deny", "negar", "nope", "never", "nunca", "wait", "espere",
})


def _user_approval() -> tuple[str, str]:
    """``(request_id, answer)`` of a recent, unused, positive user answer to an
    ask_user kind=choice in this session; raises ValueError otherwise.

    Deterministic gate: the model cannot self-approve because the record comes
    from the session store (``status='answered'``: a human answered; yolo
    auto-answers are ``auto_answered`` and never count).
    """
    sid = _sid()
    store = get_session_store()
    if not sid or store is None:
        raise ValueError("approve_phase needs a live session; cannot verify a user answer")
    for ev in store.recent_user_choice_answers(sid, within_minutes=_APPROVAL_WINDOW_MIN):
        ans = str(ev["answer"]).strip()
        if ev["choices"] and ans not in [str(c) for c in ev["choices"]]:
            continue  # free-text / not one of the offered options
        if ans.lower().strip(" .!") in _NEGATIVE:
            continue
        return ev["request_id"], ans
    raise ValueError(
        "no user approval found: ask the user via ask_user kind=choice (options Continue/Stop) "
        f"and call approve_phase only after they answered Continue (within {_APPROVAL_WINDOW_MIN} min)"
    )


def handle_plan_tool(args: dict[str, Any]) -> str:
    """Dispatch a plan action; returns JSON ``{"ok": true, ...}`` or ``{"ok": false, "error": ...}``."""
    action = args.get("action", "")
    try:
        if action == "create":
            path, plan = vp.create_plan(
                args.get("title", ""), args.get("context", ""), args.get("phases") or [], _sid()
            )
            return _out(path, plan)
        if action == "get_active":
            found = vp.active_plan(_sid())
            if not found:
                return json.dumps({"ok": True, "plan": None})
            return _out(*found)
        if action == "get":
            if not (args.get("path") or "").strip():
                raise ValueError("`path` is required for get")
            return _out(*_target(args))

        if action == "revise":
            path, plan = _target(args)
            vp.revise_plan(plan, args.get("title"), args.get("context"), args.get("phases"))
            vp.write_plan(path, plan)
            return _out(path, plan)

        if action not in ("update_step", "advance_phase", "approve_phase", "set_status"):
            return json.dumps({"ok": False, "error": f"unknown action: {action!r}"})
        path, plan = _target(args)
        extra: dict[str, Any] = {}
        if action == "update_step":
            if not args.get("step"):
                raise ValueError("`step` is required for update_step")
            vp.update_step(plan, str(args["step"]), args.get("status") or "done", args.get("note") or "")
        elif action == "approve_phase":
            rid, answer = _user_approval()
            if rid == plan.approved_by:
                raise ValueError("that user answer was already used to approve a phase; ask again")
            extra = {"approved_phase": vp.approve_phase(plan, rid, answer)}
        elif action == "advance_phase":
            extra = vp.advance_phase(plan, bool(args.get("force")))
        else:
            if not args.get("status"):
                raise ValueError("`status` is required for set_status")
            vp.set_status(plan, args["status"], args.get("note") or "")
        vp.write_plan(path, plan)
        return _out(path, plan, **extra)
    except (KeyError, ValueError, FileNotFoundError, OSError) as exc:
        return json.dumps({"ok": False, "error": str(exc)})
