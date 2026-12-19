# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Vault-backed plan I/O and pure mutation helpers.

Every mutating helper appends a timestamped line to the plan's ``## Log``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .. import vault
from .models import ACTIVE_STATUSES, PLAN_STATUSES, STEP_STATUSES, Phase, Plan, Step
from .parser import _slug, parse, serialize


def step_text(raw: Any) -> str:
    """Step text. The model sometimes sends ``{"id","text"}`` (or the Python
    repr of it) instead of a string; extracts only the ``text``."""
    if isinstance(raw, dict):
        return str(raw.get("text") or raw.get("step") or "").strip()
    s = str(raw).strip()
    if s.startswith("{") and s.endswith("}"):
        import ast
        try:
            d = ast.literal_eval(s)
        except (ValueError, SyntaxError):
            return s
        if isinstance(d, dict) and isinstance(d.get("text"), str):
            return d["text"].strip()
    return s

PLANS_DIR = "plans"


def _now() -> datetime:
    return datetime.now()


def append_log(plan: Plan, message: str) -> None:
    plan.log.append(f"- {_now().strftime('%Y-%m-%d %H:%M')} {message}")


def read_plan(path: str) -> Plan:
    return parse(vault.read_file(path)["content"])


def write_plan(path: str, plan: Plan) -> None:
    vault.write_file(path, serialize(plan))


def resolve_path(ref: str) -> str:
    """Accept a full vault path, ``plans/x.md``, a bare filename or a plan id."""
    ref = vault.normalize_rel(ref)
    if not ref.startswith(PLANS_DIR + "/"):
        ref = f"{PLANS_DIR}/{ref}"
    if not ref.endswith(".md"):
        ref += ".md"
    return ref


def list_plan_paths() -> list[str]:
    """All ``plans/*.md`` paths, newest first (filenames start with the date)."""
    return sorted((e.path for e in _plan_entries()), reverse=True)


def _plan_entries() -> list[Any]:
    return [
        e for e in vault.list_tree()
        if e.type == "file" and e.path.startswith(PLANS_DIR + "/")
        and e.path.endswith(".md") and e.path.count("/") == 1
    ]


def active_plan(session_id: str) -> tuple[str, Plan] | None:
    """Most recent draft/approved/executing plan owned by ``session_id``."""
    best: tuple[tuple, str, Plan] | None = None
    for entry in _plan_entries():
        path = entry.path
        try:
            plan = read_plan(path)
        except (OSError, ValueError):
            continue
        if plan.session_id != (session_id or "") or plan.status not in ACTIVE_STATUSES:
            continue
        key = (plan.created or "", entry.mtime or 0.0, path)
        if best is None or key > best[0]:
            best = (key, path, plan)
    return (best[1], best[2]) if best else None


def build_plan(
    title: str,
    context: str = "",
    phases: list[dict[str, Any]] | None = None,
    session_id: str = "",
    plan_id: str = "",
) -> Plan:
    now = _now()
    plan = Plan(
        id=plan_id, title=title, session_id=session_id or "",
        created=now.strftime("%Y-%m-%d %H:%M"), context=(context or "").strip(),
    )
    for i, spec in enumerate(phases or [], 1):
        gate = spec.get("gate") if spec.get("gate") in ("auto", "user") else "user"
        ph = Phase(number=i, name=str(spec.get("name") or f"Phase {i}"), gate=gate)
        for j, text in enumerate(spec.get("steps") or [], 1):
            ph.body.append(Step(id=f"{i}.{j}", text=step_text(text)))
        ph.exit_check = str(spec.get("exit_check") or "")
        plan.phases.append(ph)
    return plan


def create_plan(
    title: str,
    context: str = "",
    phases: list[dict[str, Any]] | None = None,
    session_id: str = "",
) -> tuple[str, Plan]:
    if not (title or "").strip():
        raise ValueError("`title` is required")
    base = f"{_now().strftime('%Y-%m-%d')}-{_slug(title)}"
    existing = set(list_plan_paths())
    plan_id, n = base, 1
    while f"{PLANS_DIR}/{plan_id}.md" in existing:
        n += 1
        plan_id = f"{base}-{n}"
    plan = build_plan(title.strip(), context, phases, session_id, plan_id)
    append_log(plan, "plan created")
    path = f"{PLANS_DIR}/{plan_id}.md"
    write_plan(path, plan)
    return path, plan


def revise_plan(
    plan: Plan,
    title: str | None = None,
    context: str | None = None,
    phases: list[dict[str, Any]] | None = None,
) -> None:
    """Rewrite a draft plan's title/context/phases in place (same id/path/log)."""
    if plan.status != "draft":
        raise ValueError(
            f"plan is {plan.status!r}; only a draft can be revised (create a new plan instead)"
        )
    if title is None and context is None and phases is None:
        raise ValueError("nothing to revise: pass title, context and/or phases")
    if title is not None:
        if not title.strip():
            raise ValueError("`title` cannot be empty")
        plan.title = title.strip()
    if context is not None:
        plan.context = context.strip()
    if phases is not None:
        plan.phases = build_plan(plan.title, "", phases).phases
        plan.current_phase = 1
        plan.approved_phase = 0
        plan.approved_by = ""
    append_log(plan, "plan revised")


def update_step(plan: Plan, step_id: str, status: str, note: str = "") -> Step:
    if status not in STEP_STATUSES:
        raise ValueError(f"step status must be one of {list(STEP_STATUSES)}")
    found = plan.find_step(step_id)
    if not found:
        raise ValueError(f"no such step: {step_id!r}")
    step = found[1]
    step.status = status
    if plan.status == "approved":
        plan.status = "executing"
        append_log(plan, "status approved -> executing")
    append_log(plan, f"step {step.id} {status}" + (f": {note.strip()}" if note and note.strip() else ""))
    return step


def advance_phase(plan: Plan, force: bool = False) -> dict[str, Any]:
    """Move to the next phase. Raises ValueError if the current phase has open
    steps (unless ``force``). After the last phase the plan becomes ``done``."""
    cur = plan.phase(plan.current_phase)
    if cur is None:
        raise ValueError(f"current_phase {plan.current_phase} does not exist")
    open_ids = [s.id for s in cur.steps if s.status == "open"]
    if open_ids and not force:
        raise ValueError(f"phase {cur.number} has open steps: {open_ids} (use force=true to override)")
    later = sorted(p.number for p in plan.phases if p.number > cur.number)
    if not later:
        plan.status = "done"
        append_log(plan, f"phase {cur.number} complete; plan done" + (" (forced)" if open_ids else ""))
        return {"done": True, "current_phase": cur.number}
    if plan.phase(later[0]).gate == "user" and plan.approved_phase != later[0]:  # type: ignore[union-attr]
        raise ValueError(
            f"phase {later[0]} has gate=user and is not approved: ask the user via "
            "ask_user kind=choice (Continue/Stop), then call plan action=approve_phase "
            "once they chose Continue (force does not bypass this gate)"
        )
    plan.current_phase = later[0]
    if plan.status in ("draft", "approved"):
        plan.status = "executing"
    append_log(plan, f"phase {cur.number} complete -> phase {later[0]}" + (" (forced)" if open_ids else ""))
    return {"done": False, "current_phase": later[0], "gate": plan.phase(later[0]).gate}  # type: ignore[union-attr]


def approve_phase(plan: Plan, request_id: str, answer: str = "") -> int:
    """Record the user's approval to enter the next phase; returns its number."""
    later = sorted(p.number for p in plan.phases if p.number > plan.current_phase)
    if not later:
        raise ValueError("there is no next phase to approve")
    plan.approved_phase = later[0]
    plan.approved_by = request_id
    append_log(plan, f"phase {later[0]} approved by user (ask_user {request_id}: {answer.strip()[:60]})")
    return later[0]


def set_status(plan: Plan, status: str, note: str = "") -> None:
    if status not in PLAN_STATUSES:
        raise ValueError(f"plan status must be one of {list(PLAN_STATUSES)}")
    old, plan.status = plan.status, status
    append_log(plan, f"status {old} -> {status}" + (f": {note.strip()}" if note and note.strip() else ""))
