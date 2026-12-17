"""Workflow manifest: parsing and static validation (``dry_run``).

A workflow definition is YAML living in the vault. Stage types are a closed
set; there is deliberately no ``python_import``: stages can only call tools,
agents, gates and sub-flows that the platform already exposes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from .expr import ExprError, compile_expr, referenced_outputs

STAGE_TYPES = {"tool", "agent", "gate", "branch", "wait", "subflow", "mcp_tool"}
# Only triggers that actually fire. Accepting a type that nothing dispatches
# would let a workflow validate, activate and then silently never run.
TRIGGER_TYPES = {"manual", "api", "cron", "webhook", "kanban", "vault", "flow", "hook"}
PLANNED_TRIGGER_TYPES = {"calendar", "channel", "satellite", "mcp"}
KANBAN_EVENTS = {"created", "moved", "failed", "done"}
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


class ManifestError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class RetryPolicy:
    max_attempts: int = 1
    backoff_s: float = 0.0


@dataclass
class Stage:
    id: str
    type: str
    run_after: list[str] = field(default_factory=list)
    run_if: str | None = None
    config: dict[str, Any] = field(default_factory=dict)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    rollback: dict[str, Any] | None = None


@dataclass
class Trigger:
    type: str
    config: dict[str, Any] = field(default_factory=dict)


@dataclass
class Workflow:
    id: str
    version: int
    stages: list[Stage]
    name: str = ""
    description: str = ""
    triggers: list[Trigger] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)  # empty = owner only
    enabled: bool = False
    expose_mcp: bool = False

    def stage(self, sid: str) -> Stage:
        return next(s for s in self.stages if s.id == sid)


def load_yaml(text: str) -> Workflow:
    """Parse + validate. Raises ManifestError listing every problem found."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ManifestError([f"invalid YAML: {e}"]) from e
    if not isinstance(raw, dict):
        raise ManifestError(["manifest must be a mapping"])
    wf, errors = _build(raw)
    errors += validate(wf)
    if errors:
        raise ManifestError(errors)
    return wf


def _build(raw: dict[str, Any]) -> tuple[Workflow, list[str]]:
    errors: list[str] = []
    stages: list[Stage] = []
    for i, s in enumerate(raw.get("stages") or []):
        if not isinstance(s, dict) or "id" not in s:
            errors.append(f"stages[{i}]: must be a mapping with 'id'")
            continue
        ra = s.get("run_after") or []
        if isinstance(ra, str):
            ra = [ra]
        rp = s.get("retry") or {}
        cfg = {k: v for k, v in s.items() if k not in {"id", "type", "run_after", "run_if", "retry", "rollback"}}
        stages.append(
            Stage(
                id=str(s["id"]),
                type=str(s.get("type", "")),
                run_after=[str(x) for x in ra],
                run_if=s.get("run_if"),
                config=cfg,
                retry=RetryPolicy(int(rp.get("max_attempts", 1)), float(rp.get("backoff_s", 0))),
                rollback=s.get("rollback"),
            )
        )
    triggers = []
    for t in raw.get("triggers") or []:
        if isinstance(t, str):
            t = {"type": t}
        if isinstance(t, dict):
            triggers.append(Trigger(str(t.get("type", "")), {k: v for k, v in t.items() if k != "type"}))
    wf = Workflow(
        id=str(raw.get("id", "")),
        version=int(raw.get("version", 1) or 1),
        name=str(raw.get("name", "")),
        description=str(raw.get("description", "") or ""),
        stages=stages,
        triggers=triggers,
        groups=[str(g) for g in (raw.get("groups") or [])],
        enabled=bool(raw.get("enabled", False)),
        expose_mcp=raw.get("expose") == "mcp",
    )
    if raw.get("expose") not in (None, "mcp"):
        errors.append("expose must be 'mcp' (the only supported value)")
    return wf, errors


def topo_order(wf: Workflow) -> list[str] | None:
    """Deterministic topological order (declaration order breaks ties); None if cyclic."""
    deps = {s.id: set(s.run_after) for s in wf.stages}
    order: list[str] = []
    done: set[str] = set()
    while len(order) < len(deps):
        ready = [s.id for s in wf.stages if s.id not in done and deps[s.id] <= done]
        if not ready:
            return None
        order.append(ready[0])
        done.add(ready[0])
    return order


def _ancestors(wf: Workflow, sid: str) -> set[str]:
    by_id = {s.id: s for s in wf.stages}
    seen: set[str] = set()
    stack = list(by_id[sid].run_after)
    while stack:
        x = stack.pop()
        if x in seen or x not in by_id:
            continue
        seen.add(x)
        stack.extend(by_id[x].run_after)
    return seen


def validate(wf: Workflow) -> list[str]:
    """Static checks (the ``dry_run``): ids, types, refs, cycles, expressions."""
    errs: list[str] = []
    if not _ID_RE.match(wf.id):
        errs.append(f"workflow id {wf.id!r} must match {_ID_RE.pattern}")
    if not wf.stages:
        errs.append("workflow has no stages")
    ids = [s.id for s in wf.stages]
    for dup in {i for i in ids if ids.count(i) > 1}:
        errs.append(f"duplicate stage id: {dup}")
    known = set(ids)
    for s in wf.stages:
        if not _ID_RE.match(s.id):
            errs.append(f"stage id {s.id!r} must match {_ID_RE.pattern}")
        if s.type not in STAGE_TYPES:
            errs.append(f"stage {s.id}: unknown type {s.type!r}")
        if s.retry.max_attempts < 1:
            errs.append(f"stage {s.id}: retry.max_attempts must be >= 1")
        for d in s.run_after:
            if d not in known:
                errs.append(f"stage {s.id}: run_after references unknown stage {d!r}")
            if d == s.id:
                errs.append(f"stage {s.id}: depends on itself")
        if s.run_if is not None:
            try:
                tree = compile_expr(str(s.run_if))
            except ExprError as e:
                errs.append(f"stage {s.id}: run_if: {e}")
            else:
                if all(d in known for d in s.run_after):
                    up = _ancestors(wf, s.id)
                    for ref in referenced_outputs(tree):
                        if ref not in up:
                            errs.append(f"stage {s.id}: run_if reads outputs.{ref} which is not upstream")
        if s.type == "tool" and not s.config.get("tool"):
            errs.append(f"stage {s.id}: tool stage needs 'tool'")
        if s.type == "agent" and not s.config.get("goal"):
            errs.append(f"stage {s.id}: agent stage needs 'goal'")
        if s.type == "subflow" and not s.config.get("workflow"):
            errs.append(f"stage {s.id}: subflow stage needs 'workflow'")
        if s.type == "mcp_tool" and not (s.config.get("server") and s.config.get("tool")):
            errs.append(f"stage {s.id}: mcp_tool stage needs 'server' and 'tool'")
    for t in wf.triggers:
        if t.type == "mcp":
            errs.append("there is no 'mcp' trigger: set top-level `expose: mcp` to let MCP clients run this workflow")
        elif t.type in PLANNED_TRIGGER_TYPES:
            errs.append(f"trigger type {t.type!r} is not available yet")
        elif t.type not in TRIGGER_TYPES:
            errs.append(f"unknown trigger type {t.type!r}")
        elif t.type == "vault" and not t.config.get("path"):
            errs.append("vault trigger needs 'path' (glob, e.g. inbox/*.md)")
        elif t.type == "flow" and not t.config.get("workflow"):
            errs.append("flow trigger needs 'workflow' (id of the upstream workflow)")
        elif t.type == "flow" and t.config.get("workflow") == wf.id:
            errs.append("flow trigger cannot point at its own workflow")
        elif t.type == "kanban" and t.config.get("event") not in (None, *KANBAN_EVENTS):
            errs.append(f"kanban trigger event must be one of {sorted(KANBAN_EVENTS)}")
        elif t.type == "hook" and not _ID_RE.match(str(t.config.get("hook", ""))):
            errs.append("hook trigger needs 'hook' (name, same slug rules as an id)")
        elif t.type == "cron" and not t.config.get("schedule"):
            errs.append("cron trigger needs 'schedule'")
    if not errs and topo_order(wf) is None:
        errs.append("dependency cycle among stages")
    return errs
