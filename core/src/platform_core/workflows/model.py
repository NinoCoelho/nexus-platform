# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Workflow manifest: parsing and static validation (``dry_run``).

A workflow definition is YAML living in the vault. Stage types are a closed
set; there is deliberately no ``python_import``: stages call tools, agents, gates
and sub-flows that the platform already exposes, and ``python`` code runs only in
the server sandbox, never in this process.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from .expr import ExprError, compile_expr, referenced_outputs, template_errors
from .python_stage import MAX_CODE_BYTES, file_error

# Reasoning levels an agent stage may pin ("auto" = the model/gateway default).
REASONING_CHOICES = frozenset({"auto", "off", "low", "medium", "high", "max"})
STAGE_TYPES = {"tool", "agent", "gate", "branch", "wait", "subflow", "mcp_tool", "python"}
# Only triggers that actually fire. Accepting a type that nothing dispatches
# would let a workflow validate, activate and then silently never run.
TRIGGER_TYPES = {"manual", "api", "cron", "webhook", "kanban", "vault", "flow", "hook", "satellite", "m365", "google"}
PLANNED_TRIGGER_TYPES = {"calendar", "channel", "mcp"}
SENSOR_HOOK_PREFIX = "sensor-"  # reserved for satellite sensors; plain `hook` triggers cannot use it
KANBAN_EVENTS = {"created", "moved", "failed", "done"}
M365_FILE_KINDS = ("created", "modified", "deleted")
M365_EVENTS = {"mail.received", "mail.sent", "calendar.upcoming", "teams.message", "file.changed"}
M365_MAX_MINUTES_BEFORE = 1440
GOOGLE_EVENTS = {"mail.received", "mail.sent", "calendar.upcoming", "file.changed"}
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


MAX_CHOICES = 12


def _check_choose(s: Stage) -> list[str]:
    """Agent routing: ``choose`` lists the branches the agent may pick, ``default`` is the fallback."""
    ch = s.config.get("choose")
    if not isinstance(ch, list) or not (2 <= len(ch) <= MAX_CHOICES) or not all(
        isinstance(c, str) and _ID_RE.match(c) for c in ch
    ):
        return [f"stage {s.id}: 'choose' must be a list of 2-{MAX_CHOICES} labels (lowercase slugs)"]
    errs = []
    if len(set(ch)) != len(ch):
        errs.append(f"stage {s.id}: 'choose' has duplicate labels")
    if s.config.get("default") is not None and s.config["default"] not in ch:
        errs.append(f"stage {s.id}: 'default' must be one of choose")
    return errs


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
    # Error handler: stages it covers, or "*" for the whole workflow. None = an ordinary stage.
    on_error: list[str] | str | None = None
    handled: bool = False  # True: the covered failure counts as dealt with and the run goes on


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


def _on_error(value: Any) -> list[str] | str | None:
    if value is None or value == "*":
        return value
    return [str(x) for x in value] if isinstance(value, list) else str(value)


def error_branches(wf: Workflow) -> dict[str, set[str]]:
    """Stages that only run after a failure: ``{stage id: ids of the handlers it descends from}``.

    A handler is a stage with ``on_error``; whatever runs after it (and only after it) belongs to
    its branch."""
    out = {s.id: {s.id} for s in wf.stages if s.on_error is not None}
    changed = True
    while changed:
        changed = False
        for s in wf.stages:
            if s.on_error is not None:
                continue
            roots = set().union(*(out.get(d, set()) for d in s.run_after)) if s.run_after else set()
            if roots - out.get(s.id, set()):
                out[s.id] = out.get(s.id, set()) | roots
                changed = True
    return out


def handler_for(wf: Workflow, sid: str) -> Stage | None:
    """The handler of a failed stage: one that names it wins over the workflow-wide ``"*"``."""
    if sid in error_branches(wf):
        return None  # there is no handler of a handler
    named = next((s for s in wf.stages if isinstance(s.on_error, list) and sid in s.on_error), None)
    return named or next((s for s in wf.stages if s.on_error == "*"), None)


def _check_error_handlers(wf: Workflow) -> list[str]:
    errs: list[str] = []
    branches = error_branches(wf)
    if wf.stages and len(branches) == len(wf.stages):
        errs.append("every stage is part of an error branch: the workflow would do nothing")
    known = {s.id for s in wf.stages}
    covered: dict[str, str] = {}
    catch_all = [s.id for s in wf.stages if s.on_error == "*"]
    if len(catch_all) > 1:
        errs.append(f"only one stage may have on_error: '*' (found {', '.join(catch_all)})")
    for s in wf.stages:
        if s.on_error is not None:
            if s.run_after:
                errs.append(f"stage {s.id}: an error handler cannot have run_after (it runs when a covered stage fails)")
            if isinstance(s.on_error, str) and s.on_error != "*":
                errs.append(f"stage {s.id}: on_error must be a list of stage ids or '*'")
            if s.on_error == []:
                errs.append(f"stage {s.id}: error handler covers no stage")
            for c in s.on_error if isinstance(s.on_error, list) else []:
                if c not in known:
                    errs.append(f"stage {s.id}: on_error references unknown stage {c!r}")
                elif c in branches:
                    errs.append(f"stage {s.id}: on_error cannot cover {c!r}, which is part of an error branch")
                elif c in covered:
                    errs.append(f"stage {s.id}: {c!r} already has the error handler {covered[c]!r}")
                else:
                    covered[c] = s.id
        if s.id in branches:
            if s.type == "gate":
                errs.append(f"stage {s.id}: an approval (gate) is not supported in an error branch")
            if s.on_error is None and (len(branches[s.id]) > 1 or any(d in known and d not in branches for d in s.run_after)):
                errs.append(f"stage {s.id}: cannot run after both the error branch of a handler and other stages")
    return errs


def _build(raw: dict[str, Any]) -> tuple[Workflow, list[str]]:
    errors: list[str] = []
    stages: list[Stage] = []
    for i, s in enumerate(raw.get("stages") or []):
        if not isinstance(s, dict) or "id" not in s:
            errors.append(f"stages[{i}]: must be a mapping with 'id'")
            continue
        ra = s.get("run_after") or []
        if "handled" in s and not (isinstance(s["handled"], bool) and "on_error" in s):
            errors.append(f"stage {s['id']}: 'handled' is true/false and only valid with 'on_error'")
        if isinstance(ra, str):
            ra = [ra]
        rp = s.get("retry") or {}
        cfg = {k: v for k, v in s.items() if k not in {"id", "type", "run_after", "run_if", "retry", "rollback", "on_error", "handled"}}
        stages.append(
            Stage(
                id=str(s["id"]),
                type=str(s.get("type", "")),
                run_after=[str(x) for x in ra],
                run_if=s.get("run_if"),
                config=cfg,
                retry=RetryPolicy(int(rp.get("max_attempts", 1)), float(rp.get("backoff_s", 0))),
                rollback=s.get("rollback"),
                on_error=_on_error(s.get("on_error")),
                handled=s.get("handled") is True,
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


_MAILBOX_RE = re.compile(r"^[A-Za-z0-9._+\-]{1,64}@[A-Za-z0-9\-]{1,63}(\.[A-Za-z0-9\-]{1,63})+$")


def connector_config_error(cfg: dict[str, Any], source: str = "m365") -> str | None:
    """Shape check of an ``m365``/``google`` trigger's filters (matched in ``triggers.py``)."""
    for key in ("from", "subject", "importance", "to", "name", "chat_id", "team_id", "channel_id", "drive_id", "folder",
                "account", "mailbox"):
        if key in cfg and (not isinstance(cfg[key], str) or not cfg[key].strip() or len(cfg[key]) > 512):
            return f"{source} trigger '{key}' must be a non-empty string"
    if "mailbox" in cfg:
        if source != "m365" or cfg["event"] not in ("mail.received", "mail.sent"):
            return f"{source} trigger 'mailbox' only applies to m365 mail.received and mail.sent"
        if not _MAILBOX_RE.fullmatch(cfg["mailbox"].strip()):
            return "m365 trigger 'mailbox' must be the e-mail address of a shared mailbox"
    for key in ("has_attachments", "mentions_me", "include_own"):
        if key in cfg and not isinstance(cfg[key], bool):
            return f"{source} trigger '{key}' must be true or false"
    if cfg["event"] == "teams.message" and not (
        cfg.get("chat_id") or (cfg.get("team_id") and cfg.get("channel_id"))
    ):
        return f"{source} trigger teams.message needs 'chat_id', or 'team_id' and 'channel_id'"
    if cfg["event"] == "file.changed" and not cfg.get("drive_id"):
        return f"{source} trigger file.changed needs 'drive_id' (a library or shared drive id, or 'me' for the user's own drive)"
    if source == "google" and cfg["event"] == "file.changed" and not cfg.get("account"):
        return "google trigger file.changed needs 'account' (the e-mail of the connected Google account)"
    if "kind" in cfg and cfg["kind"] not in M365_FILE_KINDS:
        return f"{source} trigger 'kind' must be one of {', '.join(M365_FILE_KINDS)}"
    if "folder" in cfg and not cfg["folder"].strip("/ "):
        return f"{source} trigger 'folder' must be a folder path like 'Contracts/2026' (omit it for the whole library)"
    if cfg.get("importance") not in (None, "low", "normal", "high"):
        return f"{source} trigger 'importance' must be low, normal or high"
    if source == "google" and cfg.get("importance") == "low":
        return "google trigger 'importance' must be normal or high (Gmail has no low importance)"
    if cfg["event"] == "calendar.upcoming":
        mb = cfg.get("minutes_before", 10)
        if isinstance(mb, bool) or not isinstance(mb, int) or not 1 <= mb <= M365_MAX_MINUTES_BEFORE:
            return f"{source} trigger 'minutes_before' must be an integer 1..{M365_MAX_MINUTES_BEFORE}"
    return None


def _check_python(s: Stage) -> list[str]:
    errs: list[str] = []
    code, file = s.config.get("code"), s.config.get("file")
    if (code is None) == (file is None):
        errs.append(f"stage {s.id}: python stage needs exactly one of 'code' or 'file'")
    elif code is not None:
        if not isinstance(code, str) or not code.strip():
            errs.append(f"stage {s.id}: 'code' must be Python source")
        elif len(code.encode()) > MAX_CODE_BYTES:
            errs.append(f"stage {s.id}: 'code' is larger than {MAX_CODE_BYTES} bytes")
        else:
            try:
                compile(code, f"<stage {s.id}>", "exec")  # syntax only, nothing runs
            except (SyntaxError, ValueError) as e:
                line = getattr(e, "lineno", None)
                errs.append(f"stage {s.id}: code: {getattr(e, 'msg', e)}" + (f" (line {line})" if line else ""))
    elif problem := file_error(file):
        errs.append(f"stage {s.id}: {problem}")
    if not isinstance(s.config.get("input", {}), dict):
        errs.append(f"stage {s.id}: python 'input' must be a mapping")
    timeout = s.config.get("timeout_seconds")
    if timeout is not None and (not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1):
        errs.append(f"stage {s.id}: 'timeout_seconds' must be a positive integer")
    return errs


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
        for ref, lit in re.findall(r"outputs\.([a-z][a-z0-9_-]*)\.choice\s*==\s*['\"]([^'\"]*)['\"]", str(s.run_if or "")):
            src = next((x for x in wf.stages if x.id == ref), None)
            if src is not None and src.type == "agent" and isinstance(src.config.get("choose"), list) \
                    and lit not in src.config["choose"]:
                errs.append(f"stage {s.id}: run_if compares {ref}.choice to {lit!r}, which is not in its choose list")
        if s.run_if is not None:
            try:
                tree = compile_expr(str(s.run_if))
            except ExprError as e:
                errs.append(f"stage {s.id}: run_if: {e}")
            else:
                if all(d in known for d in s.run_after):
                    up = _ancestors(wf, s.id)
                    branch = error_branches(wf)
                    if s.id in branch:  # runs after a failure anywhere: any ordinary stage may be read
                        up |= {x for x in known if x not in branch}
                    for ref in referenced_outputs(tree):
                        if ref not in up:
                            errs.append(f"stage {s.id}: run_if reads outputs.{ref} which is not upstream")
        if s.type == "tool" and not s.config.get("tool"):
            errs.append(f"stage {s.id}: tool stage needs 'tool'")
        if s.type == "agent" and not s.config.get("goal"):
            errs.append(f"stage {s.id}: agent stage needs 'goal'")
        if "bot" in s.config and s.type != "agent":
            errs.append(f"stage {s.id}: 'bot' is only valid on agent stages")
        if s.type == "agent" and "bot" in s.config and s.config["bot"] is not None and not (
            isinstance(s.config["bot"], str) and s.config["bot"].strip()
        ):
            errs.append(f"stage {s.id}: 'bot' must be a bot id (string)")
        for key in ("model", "reasoning"):
            if key in s.config and s.type != "agent":
                errs.append(f"stage {s.id}: '{key}' is only valid on agent stages")
        if s.type == "agent" and s.config.get("model") is not None and not (
            isinstance(s.config["model"], str) and s.config["model"].strip()
        ):
            errs.append(f"stage {s.id}: 'model' must be a model name (string)")
        if s.type == "agent" and s.config.get("reasoning") is not None and (
            not isinstance(s.config["reasoning"], str)
            or s.config["reasoning"].strip().lower() not in REASONING_CHOICES
        ):
            errs.append(
                f"stage {s.id}: 'reasoning' must be one of {', '.join(sorted(REASONING_CHOICES))}"
            )
        for key in ("goal", "args", "input", "prompt"):
            for bad, why in template_errors(s.config.get(key)):
                errs.append(f"stage {s.id}: {key}: invalid placeholder ${{{bad}}}: {why}")
        if "fail_prefix" in s.config and not (
            s.type == "agent" and isinstance(s.config["fail_prefix"], str) and s.config["fail_prefix"].strip()
        ):
            errs.append(f"stage {s.id}: 'fail_prefix' must be a non-empty string on an agent stage")
        if "choose" in s.config and s.type != "agent":
            errs.append(f"stage {s.id}: 'choose' is only valid on agent stages")
        if s.type == "agent" and "choose" in s.config:
            errs.extend(_check_choose(s))
        if s.type == "subflow" and not s.config.get("workflow"):
            errs.append(f"stage {s.id}: subflow stage needs 'workflow'")
        if s.type == "subflow" and not isinstance(s.config.get("input", {}), dict):
            errs.append(f"stage {s.id}: subflow 'input' must be a mapping")
        if s.type == "mcp_tool" and not (s.config.get("server") and s.config.get("tool")):
            errs.append(f"stage {s.id}: mcp_tool stage needs 'server' and 'tool'")
        if s.type == "python":
            errs.extend(_check_python(s))
        if "pin" in s.config and not isinstance(s.config["pin"], dict):
            errs.append(f"stage {s.id}: 'pin' must be a mapping (its keys become the stage outputs in test runs)")
    errs.extend(_check_error_handlers(wf))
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
        elif t.type == "hook" and str(t.config["hook"]).startswith(SENSOR_HOOK_PREFIX):
            errs.append("hook names starting with 'sensor-' are reserved: use a `satellite` trigger with `sensor:`")
        elif t.type == "satellite" and not _ID_RE.match(str(t.config.get("sensor", ""))):
            errs.append("satellite trigger needs 'sensor' (the sensor name defined on the satellite)")
        elif t.type == "satellite" and t.config.get("state", "fired") not in ("fired", "cleared", "any"):
            errs.append("satellite trigger 'state' must be fired, cleared or any")
        elif t.type == "m365" and t.config.get("event") not in M365_EVENTS:
            errs.append(f"m365 trigger needs 'event': one of {sorted(M365_EVENTS)}")
        elif t.type == "google" and t.config.get("event") not in GOOGLE_EVENTS:
            errs.append(f"google trigger needs 'event': one of {sorted(GOOGLE_EVENTS)}")
        elif t.type in ("m365", "google") and (msg := connector_config_error(t.config, t.type)):
            errs.append(msg)
        elif t.type == "cron" and not t.config.get("schedule"):
            errs.append("cron trigger needs 'schedule'")
    if not errs and topo_order(wf) is None:
        errs.append("dependency cycle among stages")
    return errs
