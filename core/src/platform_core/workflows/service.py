# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""WorkflowService: vault-backed definitions + run orchestration + triggers.

Definitions are ``workflows/<id>.yaml`` files in the vault (source of truth;
human/agent editable, synced, versioned by vault_history). Activation, webhook
tokens and cron bookkeeping are runtime state in the SQLite store.

Side effects are injected (``tool_call``, ``agent_turn``) so the service has no
dependency on the server lifespan and is unit-testable.
"""

from __future__ import annotations

import asyncio
import hashlib
import contextvars
import json
import logging
import re
import secrets
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .. import i18n
from ..connections import approval_grants
from .blocks import connector_failure, llm_block, mark
from .executor import TRIGGER_ONLY, Executor, GatePending, Handler, StageError, definition_hash
from .expr import render
from .model import ManifestError, Stage, Workflow, error_branches, load_yaml
from .python_stage import MAX_CODE_BYTES, MAX_INPUT_BYTES, Runner, file_error
from .store import COMPLETED, FAILED, PAUSED, PENDING, RUNNING, WorkflowStore
from .triggers import matches
from ..secrets_substitute import resolve as resolve_secrets

log = logging.getLogger(__name__)

# Loop guards for event triggers. A run started by an event inherits depth+1;
# events emitted from inside a run carry that depth and the workflow that
# caused them, so A->B->A cycles and self-triggering writes are cut off.
MAX_EVENT_DEPTH = 4
MAX_SUBFLOW_DEPTH = 3  # a workflow may call a workflow that calls a workflow... at most this deep
_MAX_STATUS_OUT = 8_000  # per-stage output shown in the run inspector
_MAX_SUBFLOW_OUT = 64_000  # chars of JSON handed back to the parent stage
MAX_RUNS_PER_MINUTE = 20
_DEFER_S = 10  # a rate-limited outbox event is looked at again after this long

# (workflow_id, depth) of the stage currently executing in this task. Producers
# (kanban/vault hooks) read it so events caused by a workflow are attributed to it.
CURRENT_RUN: contextvars.ContextVar[tuple[str, int] | None] = contextvars.ContextVar(
    "workflow_current_run", default=None
)


# The workflow whose "automatic execution" switch covers the current stage: a subflow
# runs under the workflow that called it.
APPROVAL_WORKFLOW: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "workflow_approval_root", default=None
)


@contextmanager
def _scoped(ctx: dict[str, Any]):
    chain = (ctx.get("trigger") or {}).get("chain") or [ctx.get("workflow_id", "")]
    root = APPROVAL_WORKFLOW.set(str(chain[0]))
    token = CURRENT_RUN.set((str(ctx.get("workflow_id", "")), int(ctx.get("depth", 0))))
    try:
        yield
    finally:
        APPROVAL_WORKFLOW.reset(root)
        CURRENT_RUN.reset(token)

WORKFLOW_DIR = "workflows"
ToolCall = Callable[[str, dict[str, Any]], Awaitable[str]]
# (goal, ctx[, bot=<bot id>][, model=...][, reasoning=...]) -> reply text, or
# {"text", "session_id", "bot", "model", "reasoning"}. Each kwarg is only passed when the stage sets it.
AgentTurn = Callable[..., Awaitable["str | dict[str, Any]"]]
McpCall = Callable[[str, str, dict[str, Any]], Awaitable[str]]
SubflowRun = Callable[[str, dict[str, Any], dict[str, Any]], Awaitable[dict[str, Any]]]

# Unattended runs can never answer HITL prompts, and these would let a stored
# (possibly agent-authored) manifest reach interactive or privileged surfaces.
DENIED_TOOLS = frozenset({
    "terminal", "ask_user", "browser", "page", "site_credentials",
    "skill_manage", "notify_user", "deliver_message", "edit_profile", "workflow_manage",
})


_DECISION_RE = re.compile(r"^[ \t]*[`*]*DECISION:[ \t]*[`*]*([a-z][a-z0-9_-]*)[`*]*[ \t]*$", re.IGNORECASE | re.MULTILINE)


def parse_decision(text: str, choose: list[str], default: str | None) -> tuple[str, str]:
    """Pull the agent's branch out of its reply: the LAST ``DECISION: x`` line wins.

    Only a label the author declared is accepted, so whatever the model (or the
    untrusted data it read) says, it can only select among authored branches.
    """
    found = list(_DECISION_RE.finditer(text))
    label = found[-1].group(1).lower() if found else None
    body = (text[: found[-1].start()] + text[found[-1].end():]).strip() if found else text.strip()
    if label in choose:
        return body, str(label)
    if default is not None:
        return body, str(default)
    raise ValueError(f"agent did not pick a valid option (expected one of {', '.join(choose)}; got {label!r})")


def leaf_outputs(store: WorkflowStore, wf: Workflow, run_id: str) -> dict[str, Any]:
    """Outputs of the stages nothing depends on: what a finished workflow "returns"."""
    depended = {d for s in wf.stages for d in s.run_after}
    branches = error_branches(wf)
    outs = store.outputs(run_id)
    return {s.id: outs[s.id] for s in wf.stages if s.id not in depended and s.id not in branches and s.id in outs}


def build_handlers(
    tool_call: ToolCall | None,
    agent_turn: AgentTurn | None,
    mcp_call: McpCall | None = None,
    subflow_run: SubflowRun | None = None,
    python_run: Runner | None = None,
) -> dict[str, Handler]:
    def env(ctx: dict[str, Any]) -> dict[str, Any]:
        return {"payload": ctx["payload"], "trigger": ctx["trigger"]}

    def _stage_args(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        # `$NAME` secrets are resolved on the AUTHORED template, before `${...}` rendering:
        # data coming from a trigger payload can never smuggle a `$SECRET` into a call.
        return render(resolve_secrets(stage.config.get("args") or {}), env(ctx))

    async def tool(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        name = str(stage.config["tool"])
        if name in DENIED_TOOLS:
            raise PermissionError(f"tool {name!r} is not allowed in workflows")
        if tool_call is None:
            raise RuntimeError("tool execution is not wired")
        args = _stage_args(stage, ctx)
        with _scoped(ctx):
            result = await tool_call(name, args)
        if failure := connector_failure(name, result):
            raise failure
        return {"result": result}

    async def mcp_tool(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        if mcp_call is None:
            raise RuntimeError("MCP is not wired")
        args = _stage_args(stage, ctx)
        server = str(stage.config["server"])
        with _scoped(ctx):
            try:
                text = await mcp_call(server, str(stage.config["tool"]), args)
            except Exception as e:
                if str(e).endswith("is not connected"):
                    mark(e, {"error_code": "mcp_not_connected", "block_key": f"conn:{server}"})
                raise
        return {"result": text}

    async def agent(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        if agent_turn is None:
            raise RuntimeError("agent execution is not wired")
        goal = render(str(stage.config["goal"]), env(ctx))
        choose = stage.config.get("choose")
        if choose:
            goal += (
                "\n\nWhen you are done, decide which branch the workflow takes and end your reply with "
                f"one final line exactly like `DECISION: <label>` where <label> is one of: {', '.join(choose)}."
            )
        bot = str(stage.config["bot"]).strip() if stage.config.get("bot") else None
        kwargs: dict[str, Any] = {"bot": bot} if bot else {}
        for key in ("model", "reasoning"):
            val = stage.config.get(key)
            if isinstance(val, str) and val.strip():
                kwargs[key] = val.strip()
        with _scoped(ctx):
            try:
                res = await agent_turn(goal, ctx, **kwargs)
            except Exception as e:
                mark(e, llm_block(e))
                raise
        meta: dict[str, Any] = {}
        if isinstance(res, dict):
            text = str(res.get("text") or "")
            meta = {k: res[k] for k in ("session_id", "bot", "model", "reasoning") if res.get(k)}
        else:
            text = res
        prefix = str(stage.config.get("fail_prefix") or "").strip().lower()
        # leading markdown (**bold**, headings, quotes) does not hide the marker
        if prefix and text.lstrip(" \t\r\n*_#>`").lower().startswith(prefix):
            raise StageError(f"agent_reported_failure: {text.strip()[:400]}",
                             {**meta, "error_code": "agent_reported_failure"}, retryable=False)
        if not choose:
            return {"text": text, **meta}
        text, choice = parse_decision(text, choose, stage.config.get("default"))
        return {"text": text, "choice": choice, **meta}

    async def subflow(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        if subflow_run is None:
            raise RuntimeError("subflows are not wired")
        child_input = render(stage.config.get("input") or {}, env(ctx))
        return await subflow_run(str(stage.config["workflow"]), child_input, ctx)

    def _python_code(stage: Stage) -> str:
        if stage.config.get("code") is not None:
            return str(stage.config["code"])  # never rendered: data only enters through `inputs`
        path = stage.config.get("file")
        if problem := file_error(path):
            raise StageError(problem, retryable=False)
        from .. import vault

        target = vault.resolve_path(str(path))
        if not target.is_file():
            raise StageError(f"script {path!r} not found in the vault", retryable=False)
        if target.stat().st_size > MAX_CODE_BYTES:
            raise StageError(f"script {path!r} is larger than {MAX_CODE_BYTES} bytes", retryable=False)
        return target.read_text(encoding="utf-8")

    async def python(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        with _scoped(ctx):
            # same rule as a connector write inside a workflow: nobody is there to answer
            if not (approval_grants.yolo(unattended=True)
                    or approval_grants.workflow_auto(APPROVAL_WORKFLOW.get() or "")):
                raise StageError(i18n.t("approvals.workflow_blocked", i18n.current_language()),
                                 {"error_code": "approval_required"}, retryable=False)
            if python_run is None:
                raise StageError("python stages are not available here", retryable=False)
            inputs = render(stage.config.get("input") or {}, env(ctx))
            if len(json.dumps(inputs, default=str).encode()) > MAX_INPUT_BYTES:
                raise StageError(f"'input' is larger than {MAX_INPUT_BYTES} bytes", retryable=False)
            return await python_run({
                "code": _python_code(stage),
                "inputs": inputs,
                "timeout_seconds": stage.config.get("timeout_seconds"),
                "workflow_id": ctx.get("workflow_id", ""),
                "stage_id": stage.id,
            })

    async def gate(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        raise GatePending(
            str(render(stage.config.get("prompt", "Approval required"), env(ctx))),
            stage.config.get("schema"),
        )

    async def branch(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        return {}

    async def wait(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        secs = min(float(stage.config.get("seconds", 0)), 3600.0)
        await asyncio.sleep(secs)
        return {"waited_s": secs}

    return {
        "tool": tool, "agent": agent, "gate": gate, "branch": branch, "wait": wait,
        "mcp_tool": mcp_tool, "subflow": subflow, "python": python,
    }


class WorkflowService:
    def __init__(
        self,
        store: WorkflowStore,
        vault_root: Callable[[], Path],
        *,
        tool_call: ToolCall | None = None,
        agent_turn: AgentTurn | None = None,
        mcp_call: McpCall | None = None,
        python_run: Runner | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        allowed: Callable[[], bool] = lambda: True,
        on_gate: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        on_gate_closed: Callable[[str], None] | None = None,
        on_failed: Callable[[dict[str, Any]], None] | None = None,
        queued: bool = False,
        max_concurrent_runs: int = 0,
    ) -> None:
        self.store = store
        # True under a gateway with an event queue: it collects the outbox and runs cron
        self.queued = queued
        # Group permission (``can_workflows``), re-read on every call so that
        # revoking it stops cron/webhook/manual runs on the next tick, no respawn.
        self.allowed = allowed
        self._vault_root = vault_root
        self.executor = Executor(
            store, build_handlers(tool_call, agent_turn, mcp_call, self._run_subflow, python_run), sleep=sleep
        )
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._slots = asyncio.Semaphore(max_concurrent_runs) if max_concurrent_runs > 0 else None
        self._waiting: set[str] = set()  # launched, no slot yet
        self._requeue: list[str] = []  # never got a slot before a restart
        self._on_gate = on_gate
        self._on_gate_closed = on_gate_closed
        self._on_failed = on_failed
        # called (sync, best-effort) whenever the set of enabled workflows may have changed
        self.on_triggers_changed: Callable[[], None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._dispatcher: asyncio.Task[None] | None = None

    def _require_allowed(self) -> None:
        if not self.allowed():
            raise PermissionError("workflows are not enabled for this group (can_workflows)")

    # -- definitions (vault) -------------------------------------------------

    def _dir(self) -> Path:
        return self._vault_root() / WORKFLOW_DIR

    def _path(self, wid: str) -> Path:
        return self._dir() / f"{wid}.yaml"

    def get_text(self, wid: str) -> str:
        p = self._path(wid)
        if not p.is_file():
            raise FileNotFoundError(f"workflow not found: {wid}")
        return p.read_text(encoding="utf-8")

    def load(self, wid: str) -> tuple[Workflow, str]:
        text = self.get_text(wid)
        return load_yaml(text), text

    def validate(self, text: str) -> list[str]:
        try:
            wf = load_yaml(text)
        except ManifestError as e:
            return e.errors
        return self.check_subflows(wf)

    def check_subflows(self, wf: Workflow) -> list[str]:
        """Cross-workflow checks the single-file validator cannot do: the target exists and is
        valid, no cycle (A -> B -> A, or itself), no gate inside (a subflow runs inline and
        cannot wait for a human), and the nesting stays within ``MAX_SUBFLOW_DEPTH``."""
        errs: list[str] = []
        checked: set[str] = set()

        def visit(w: Workflow, path: list[str]) -> None:
            for s in w.stages:
                if s.type != "subflow":
                    continue
                tid = str(s.config.get("workflow") or "")
                if not tid:
                    continue  # the manifest validator already reports it
                if tid in path:
                    errs.append(f"stage {s.id}: subflow {tid!r} would create a cycle ({' -> '.join([*path, tid])})")
                    continue
                if len(path) > MAX_SUBFLOW_DEPTH:
                    errs.append(f"stage {s.id}: subflows nested deeper than {MAX_SUBFLOW_DEPTH} levels")
                    continue
                try:
                    child, _ = self.load(tid)
                except Exception:  # noqa: BLE001 — missing file, bad YAML, anything
                    errs.append(f"stage {s.id}: subflow target {tid!r} does not exist or is invalid")
                    continue
                if tid not in checked:
                    checked.add(tid)
                    if any(x.type == "gate" for x in child.stages):
                        errs.append(f"stage {s.id}: subflow {tid!r} has a gate stage; subflows run inline and cannot wait for approval")
                visit(child, [*path, tid])

        visit(wf, [wf.id])
        return errs

    async def _run_subflow(self, wid: str, child_input: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        """Run another workflow inline for a ``subflow`` stage and hand back its leaf outputs.

        Inline on purpose: it does not emit ``flow.*`` events nor gate notifications (the child
        is an implementation detail of the parent), and runtime guards re-check what ``save``
        checked, because a definition can change between saving the parent and running it.
        """
        trig = ctx.get("trigger") or {}
        chain = list(trig.get("chain") or [ctx["workflow_id"]])
        depth = int(trig.get("subdepth", 0) or 0) + 1
        if depth > MAX_SUBFLOW_DEPTH:
            raise RuntimeError(f"subflows nested deeper than {MAX_SUBFLOW_DEPTH} levels")
        if wid in chain:
            raise RuntimeError(f"subflow {wid!r} would create a cycle ({' -> '.join([*chain, wid])})")
        child, text = self.load(wid)
        parent = self.store.get_run(ctx["run_id"]) or {}
        child_trigger = {
            "type": "subflow", "input": child_input, "parent_run": ctx["run_id"],
            "subdepth": depth, "chain": [*chain, wid], "depth": ctx.get("depth", 0),
        }
        run_id = self.executor.start(child, text, child_trigger, parent.get("owner"))
        status = await self.executor.execute(child, run_id)
        if status == PAUSED:
            raise RuntimeError(f"subflow {wid!r} paused at a gate; subflows cannot contain gates")
        if status != COMPLETED:
            bad = next((f"{sid}: {ev['error']}" for sid, ev in self.store.stage_states(run_id).items() if ev["status"] == FAILED and not (ev.get("output") or {}).get("handled")), status)
            raise RuntimeError(f"subflow {wid!r} {status.lower()} ({bad})")
        outputs = leaf_outputs(self.store, child, run_id)
        if len(json.dumps(outputs, ensure_ascii=False, default=str)) > _MAX_SUBFLOW_OUT:
            outputs = {"truncated": True, "stages": sorted(outputs)}
        return {"run_id": run_id, "outputs": outputs}

    def save(self, wid: str, text: str) -> Workflow:
        """Validate then write via the vault (hooks, history). Invalid text is refused."""
        wf = load_yaml(text)
        if wf.id != wid:
            raise ManifestError([f"id {wf.id!r} must equal file name {wid!r}"])
        if errs := self.check_subflows(wf):
            raise ManifestError(errs)
        from .. import vault

        if not self._path(wid).is_file():
            # a new workflow never inherits the switch of a deleted one with the same id
            self.store.set_auto_approve(wid, False)
        vault.write_file(f"{WORKFLOW_DIR}/{wid}.yaml", text)
        if self.store.get_state(wid)["enabled"]:
            self._sync_webhook_token(wf)
        self._triggers_changed()
        return wf

    def delete(self, wid: str) -> None:
        from .. import vault

        vault.delete(f"{WORKFLOW_DIR}/{wid}.yaml")
        self.store.delete_state(wid)
        self._triggers_changed()

    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        d = self._dir()
        if not d.is_dir():
            return out
        for p in sorted(d.glob("*.yaml")):
            st = self.store.get_state(p.stem)
            item: dict[str, Any] = {"id": p.stem, "enabled": st["enabled"]}
            try:
                wf = load_yaml(p.read_text(encoding="utf-8"))
                item.update(name=wf.name, stages=len(wf.stages), triggers=[t.type for t in wf.triggers], valid=True)
            except (ManifestError, OSError) as e:
                item.update(valid=False, errors=getattr(e, "errors", [str(e)]))
            out.append(item)
        return out

    # -- activation & triggers ----------------------------------------------

    def _sync_webhook_token(self, wf: Workflow) -> None:
        wants = any(t.type == "webhook" for t in wf.triggers)
        have = self.store.get_state(wf.id)["webhook_token"]
        if wants and not have:
            self.store.set_webhook_token(wf.id, secrets.token_hex(16))
        elif not wants and have:
            self.store.set_webhook_token(wf.id, None)

    def set_enabled(self, wid: str, enabled: bool) -> dict[str, Any]:
        wf, _ = self.load(wid)  # an invalid definition can never be activated
        self.store.set_enabled(wid, enabled)
        if enabled:
            self._sync_webhook_token(wf)
        self._triggers_changed()
        return self.store.get_state(wid)

    def rotate_webhook(self, wid: str) -> str:
        """New secret URL token; the old one stops working at once. Needs a webhook trigger."""
        wf, _ = self.load(wid)
        if not any(t.type == "webhook" for t in wf.triggers):
            raise ValueError("workflow has no webhook trigger")
        token = secrets.token_hex(16)
        self.store.set_webhook_token(wid, token)
        return token

    # -- automatic execution -------------------------------------------------

    def auto_approved(self, wid: str) -> bool:
        return bool(self.store.get_state(wid)["auto_approve"])

    def set_auto_approve(self, wid: str, on: bool) -> None:
        """Only for an explicit human action: the agent never calls this on its own."""
        self.get_text(wid)  # 404 for an unknown workflow
        self.store.set_auto_approve(wid, on)

    def write_summary(self, wid: str) -> list[dict[str, str]]:
        """The stages that change data, or may: ``kind`` is ``write`` (declared connector
        action) or ``maybe`` (agent and MCP stages decide at run time)."""
        out: list[dict[str, str]] = []
        seen: set[str] = set()

        def visit(current: str, prefix: str) -> None:
            if current in seen:
                return
            seen.add(current)
            try:
                wf = self.load(current)[0]
            except (FileNotFoundError, ManifestError):
                return
            for s in wf.stages:
                sid = prefix + s.id
                if s.type == "tool":
                    name = str(s.config.get("tool") or "")
                    args = s.config.get("args")
                    action = args.get("action") if isinstance(args, dict) else None
                    if approval_grants.writes(name, action):
                        out.append({"stage": sid, "kind": "write", "what": f"{name} {action or ''}".strip()})
                elif s.type == "mcp_tool":
                    what = f"{s.config.get('server')} {s.config.get('tool')}"
                    out.append({"stage": sid, "kind": "maybe", "what": what})
                elif s.type == "python":
                    out.append({"stage": sid, "kind": "maybe", "what": "python"})
                elif s.type == "agent":
                    out.append({"stage": sid, "kind": "maybe", "what": "agent"})
                elif s.type == "subflow":
                    visit(str(s.config.get("workflow") or ""), f"{sid}/")

        visit(wid, "")
        return out

    # -- runs ---------------------------------------------------------------

    async def run(
        self,
        wid: str,
        trigger: dict[str, Any] | None = None,
        owner: str | None = None,
        *,
        wait: bool = False,
        test: bool = False,
    ) -> dict[str, Any]:
        self._require_allowed()
        wf, text = self.load(wid)
        trig = dict(trigger or {"type": "manual"})
        if test:
            trig["test"] = True  # stages with a `pin` mapping return it instead of executing
        run_id = self.executor.start(wf, text, trig, owner)
        return await self._launch(wf, run_id, wait)

    async def run_stage(
        self,
        wid: str,
        sid: str,
        trigger: dict[str, Any] | None = None,
        owner: str | None = None,
        *,
        wait: bool = False,
        from_run: str | None = None,
    ) -> dict[str, Any]:
        """Test one stage in isolation: only it executes; upstream outputs come from stage pins.

        With ``from_run`` the trigger data and the outputs of that run's finished stages are
        reused (seed), so a flow can be built incrementally, one executed step at a time.
        """
        self._require_allowed()
        wf, text = self.load(wid)
        if sid not in {s.id for s in wf.stages}:
            raise KeyError(sid)
        trig: dict[str, Any] = {"type": "manual", "test": True, "only": sid}
        if from_run:
            prev = self.store.get_run(from_run)
            if prev is None or prev["workflow_id"] != wid:
                raise ValueError("from_run does not belong to this workflow")
            ptrig = prev.get("trigger") or {}
            trig.update({k: ptrig[k] for k in ("type", "input", "event", "body") if k in ptrig})
            trig["seed"] = {
                s_id: out for s_id, out in self.store.outputs(from_run).items()
            }
        trig.update(trigger or {})
        trig["test"], trig["only"] = True, sid
        run_id = self.executor.start(wf, text, trig, owner)
        return await self._launch(wf, run_id, wait)

    async def run_trigger(
        self,
        wid: str,
        trigger: dict[str, Any] | None = None,
        owner: str | None = None,
        *,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Test run that only records the trigger data (no stage executes)."""
        self._require_allowed()
        wf, text = self.load(wid)
        trig = {"type": "manual"}
        trig.update(trigger or {})
        trig["test"], trig["only"] = True, TRIGGER_ONLY
        run_id = self.executor.start(wf, text, trig, owner)
        return await self._launch(wf, run_id, wait)

    async def _launch(self, wf: Workflow, run_id: str, wait: bool) -> dict[str, Any]:
        if wait:  # a subflow runs inside its parent's slot; queuing it could deadlock
            return {"run_id": run_id, "status": await self._execute(wf, run_id)}
        task = asyncio.ensure_future(self._guard(self._execute_in_slot(wf, run_id), run_id))
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t, r=run_id: self._tasks.pop(r, None))
        return {"run_id": run_id, "status": "RUNNING"}

    async def _execute_in_slot(self, wf: Workflow, run_id: str) -> str:
        trigger = (self.store.get_run(run_id) or {}).get("trigger") or {}
        # a test run has someone watching it in the editor: it does not queue
        if self._slots is None or trigger.get("test"):
            return await self._execute(wf, run_id)
        self._waiting.add(run_id)
        try:
            await self._slots.acquire()
        finally:
            self._waiting.discard(run_id)
        try:
            return await self._execute(wf, run_id)
        finally:
            self._slots.release()

    def load_stats(self) -> dict[str, int]:
        queued = len(self._waiting)
        return {"active": len(self._tasks) - queued, "queued": queued}

    async def _execute(self, wf: Workflow, run_id: str) -> str:
        """Run to the next stopping point, then announce the outcome.

        FAILED/COMPLETED emit a ``flow.*`` event (other workflows may trigger on
        it); PAUSED notifies the user that a gate needs an answer.
        """
        status = await self.executor.execute(wf, run_id)
        run = self.store.get_run(run_id) or {}
        if (run.get("trigger") or {}).get("test"):
            # Test runs are invisible to the engine: no flow.* events, no gate push.
            return status
        depth = int((run.get("trigger") or {}).get("depth", 0) or 0)
        if status in (COMPLETED, FAILED):
            self.store.enqueue_event(
                f"flow.{status.lower()}",
                {"workflow": wf.id, "run_id": run_id, "status": status},
                depth=depth,
            )
            self._nudge()
            # a failed subflow fails its parent, which is the one that speaks
            if (status == FAILED and self._on_failed is not None
                    and (run.get("trigger") or {}).get("type") != "subflow"):
                try:
                    self._on_failed(self._failure_info(wf, run_id))
                except Exception:  # noqa: BLE001 — a notifier bug must not fail the run
                    log.exception("workflow failure notifier failed")
        elif status == PAUSED and self._on_gate is not None:
            try:
                res = self._on_gate(self._gate_info(wf, run_id))
                if asyncio.iscoroutine(res):
                    await res
            except Exception:  # noqa: BLE001 — a notifier bug must not fail the run
                log.exception("workflow gate notifier failed")
        return status

    def _failure_info(self, wf: Workflow, run_id: str) -> dict[str, Any]:
        info = {"workflow_id": wf.id, "workflow_name": wf.name or wf.id, "run_id": run_id,
                "error": "", "session_id": ""}
        branches = error_branches(wf)
        failed = sorted(
            (sid in branches, i, ev) for i, (sid, ev) in enumerate(self.store.stage_states(run_id).items())
            if ev["status"] == FAILED and not (ev.get("output") or {}).get("handled")
        )  # the step that broke, before a handler that also failed
        for _, _, ev in failed[:1]:
            out = ev.get("output")
            info["error"] = str(ev.get("error") or "")
            info["session_id"] = str(out.get("session_id") or "") if isinstance(out, dict) else ""
        return info

    def _gate_info(self, wf: Workflow, run_id: str) -> dict[str, Any]:
        for sid, ev in self.store.stage_states(run_id).items():
            if ev["status"] == PAUSED:
                return {
                    "workflow_id": wf.id, "workflow_name": wf.name or wf.id, "run_id": run_id,
                    "stage_id": sid, "prompt": (ev["output"] or {}).get("prompt", ""),
                }
        return {"workflow_id": wf.id, "workflow_name": wf.name or wf.id, "run_id": run_id,
                "stage_id": "", "prompt": ""}

    async def _guard(self, coro: Awaitable[str], run_id: str) -> str:
        try:
            return await coro
        except Exception:  # noqa: BLE001
            log.exception("workflow run %s crashed", run_id)
            self.store.set_run_status(run_id, "FAILED")
            return "FAILED"

    async def resume(self, run_id: str, answer: dict[str, Any] | None = None, *, wait: bool = False) -> dict[str, Any]:
        self._require_allowed()
        run = self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        wf, _ = self.load(run["workflow_id"])
        self.executor.resume(wf, run_id, answer=answer)
        if self._on_gate_closed is not None:
            try:
                self._on_gate_closed(run_id)
            except Exception:  # noqa: BLE001
                log.exception("workflow gate-closed notifier failed")
        return await self._launch(wf, run_id, wait)

    def status(self, run_id: str, *, outputs: bool = False) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        stages = {
            sid: {k: ev[k] for k in ("status", "attempt", "error", "ts")}
            for sid, ev in self.store.stage_states(run_id).items()
        }
        for sid, ev in self.store.stage_states(run_id).items():  # agent session link, also on failed stages
            if ev["status"] == FAILED and (ev.get("output") or {}).get("handled"):
                stages[sid]["handled"] = True
            if isinstance(ev.get("output"), dict) and ev["output"].get("session_id"):
                stages[sid]["session_id"] = ev["output"]["session_id"]
        if outputs:  # truncated copies for the run inspector; secrets never enter outputs' templates
            for sid, out in self.store.outputs(run_id).items():
                text = json.dumps(out, ensure_ascii=False, default=str)
                stages[sid]["output"] = out if len(text) <= _MAX_STATUS_OUT else {"truncated": text[:_MAX_STATUS_OUT] + "…"}
        out = {**{k: run[k] for k in ("id", "workflow_id", "status", "created_at", "updated_at")}, "stages": stages}
        if outputs:  # the data the run started with, so the editor can map ${trigger...} from real values
            trig = {k: v for k, v in (run.get("trigger") or {}).items() if k in ("type", "event", "input", "body")}
            text = json.dumps(trig, ensure_ascii=False, default=str)
            out["trigger"] = trig if len(text) <= _MAX_STATUS_OUT else {"type": trig.get("type"), "truncated": True}
        return out

    async def fire_webhook(self, token: str, payload: Any) -> dict[str, Any] | None:
        """Start the workflow bound to ``token`` (enabled only). None = unknown token."""
        wid = self.store.find_by_webhook_token(token)
        if wid is None or not self.allowed():
            return None
        return await self.run(wid, {"type": "webhook", "body": payload})

    async def cron_tick(self, now: datetime | None = None) -> list[str]:
        """Fire due ``cron`` triggers of enabled workflows. Called by the heartbeat driver.

        Scheduling is delegated to loom's ``parse_schedule``/``is_due`` (the same
        engine heartbeats use); this class keeps no timer of its own.
        """
        from loom.heartbeat.cron import is_due, parse_schedule

        if self.queued or not self.allowed():
            return []
        now = now or datetime.now(UTC)
        fired: list[str] = []
        for item in self.list():
            if not item["enabled"] or not item.get("valid"):
                continue
            wid = item["id"]
            try:
                wf, _ = self.load(wid)
            except Exception:  # noqa: BLE001
                continue
            crons = [t for t in wf.triggers if t.type == "cron"]
            if not crons:
                continue
            last_raw = self.store.get_state(wid)["last_cron_at"]
            last = datetime.fromisoformat(last_raw.replace("Z", "+00:00")) if last_raw else None
            for t in crons:
                try:
                    sched = parse_schedule(str(t.config.get("schedule", "")))
                except Exception:  # noqa: BLE001
                    log.warning("workflow %s: bad cron schedule %r", wid, t.config.get("schedule"))
                    continue
                if is_due(sched, last, now):
                    self.store.set_last_cron(wid, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
                    await self.run(wid, {"type": "cron", "schedule": str(t.config.get("schedule"))})
                    fired.append(wid)
                    break
        return fired

    # -- event triggers (kanban / vault / flow) via a persistent outbox --------

    def emit(self, kind: str, payload: dict[str, Any], *, depth: int | None = None,
             origin_wf: str | None = None) -> int:
        """Enqueue an event. Thread-safe; durable (survives restarts).

        When called from inside a running stage the event is attributed to that
        workflow and inherits its depth, which is what lets the dispatcher cut
        self-triggering writes and A->B->A chains.
        """
        cur = CURRENT_RUN.get()
        if cur is not None:
            origin_wf = origin_wf or cur[0]
            depth = cur[1] if depth is None else depth
        seq = self.store.enqueue_event(kind, payload, depth=depth or 0, origin_wf=origin_wf)
        self._nudge()
        return seq

    def connector_wants(self, source: str) -> list[dict[str, Any]]:
        """What the enabled workflows need from the gateway's poller (``m365`` or ``google``)."""
        wants: list[dict[str, Any]] = []
        for item in self.list():
            if not (item["enabled"] and item.get("valid")):
                continue
            try:
                wf = self.load(item["id"])[0]
            except Exception:  # noqa: BLE001
                continue
            for t in wf.triggers:
                if t.type != source:
                    continue
                want: dict[str, Any] = {"event": t.config["event"]}
                if source == "m365" and t.config.get("mailbox"):
                    want["mailbox"] = t.config["mailbox"].strip().lower()
                if source == "google" and t.config.get("account"):
                    want["account"] = t.config["account"].strip().lower()
                if t.config["event"] == "calendar.upcoming":
                    want["minutes_before"] = int(t.config.get("minutes_before", 10))
                elif t.config["event"] == "teams.message":
                    keys = ("chat_id",) if t.config.get("chat_id") else ("team_id", "channel_id")
                    want |= {k: t.config[k] for k in keys}
                elif t.config["event"] == "file.changed":
                    want["drive_id"] = t.config["drive_id"]
                if want not in wants:
                    wants.append(want)
        return wants

    def m365_wants(self) -> list[dict[str, Any]]:
        return self.connector_wants("m365")

    def google_wants(self) -> list[dict[str, Any]]:
        return self.connector_wants("google")

    def _triggers_changed(self) -> None:
        cb = self.on_triggers_changed
        if cb is not None:
            try:
                cb()
            except Exception:  # noqa: BLE001 — declaring to the gateway is best-effort
                log.warning("connector trigger declaration failed", exc_info=True)

    def _nudge(self) -> None:
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None:
            loop.call_soon_threadsafe(wake.set)

    def _enabled_workflows(self) -> list[tuple[str, Workflow]]:
        found: list[tuple[str, Workflow]] = []
        for item in self.list():
            if item["enabled"] and item.get("valid"):
                try:
                    found.append((item["id"], self.load(item["id"])[0]))
                except Exception:  # noqa: BLE001
                    continue
        return found

    def _rate_limited(self, wid: str) -> bool:
        since = (datetime.now(UTC) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return self.store.count_runs_since(wid, since) >= MAX_RUNS_PER_MINUTE

    # -- event-queue deliveries (the gateway owns the queue) ------------------

    def match_event(self, kind: str, payload: dict[str, Any]) -> list[str]:
        """Ids of the enabled workflows a queued event must run."""
        self._require_allowed()
        return [wid for wid, wf in self._enabled_workflows()
                if any(matches(t, kind, payload) for t in wf.triggers)]

    def match_target(self, wid: str, trigger_type: str, schedule: str | None = None) -> list[str]:
        """Cron ticks and webhooks already name their workflow: still enabled and wanting it?"""
        self._require_allowed()
        return [w for w, wf in self._enabled_workflows() if w == wid and any(
            t.type == trigger_type and (schedule is None or str(t.config.get("schedule")) == schedule)
            for t in wf.triggers)]

    # -- what the gateway collects from this worker ----------------------------------

    def collect_outbox(self) -> list[dict[str, Any]]:
        """Pending local events (vault, kanban, flow) that some workflow wants. The rest is
        closed here, so unrelated vault edits never reach the queue."""
        events = self.store.pending_events(200)
        if not events:
            return []
        candidates = self._enabled_workflows() if self.allowed() else []
        out: list[dict[str, Any]] = []
        for ev in events:
            skip = [w for w in (ev["origin_wf"], *ev["fired"]) if w]
            if ev["depth"] >= MAX_EVENT_DEPTH:
                self.store.mark_event(ev["seq"], "DROPPED", f"depth>={MAX_EVENT_DEPTH}")
            elif not any(wid not in skip and any(matches(t, ev["kind"], ev["payload"]) for t in wf.triggers)
                         for wid, wf in candidates):
                self.store.mark_event(ev["seq"], "DONE", "no match")
            else:
                out.append({"seq": ev["seq"], "kind": ev["kind"], "payload": ev["payload"], "depth": ev["depth"],
                            "skip": skip, "created_at": ev["created_at"]})
        return out

    def ack_outbox(self, seqs: list[int]) -> None:
        for seq in seqs:
            self.store.mark_event(seq, "DONE", "queued")

    def declarations(self) -> dict[str, list[dict[str, Any]]]:
        """Cron schedules and webhook token hashes, so the gateway can produce them while
        this worker is stopped. The token itself never leaves."""
        cron: list[dict[str, Any]] = []
        webhooks: list[dict[str, Any]] = []
        for wid, wf in self._enabled_workflows() if self.allowed() else []:
            state = self.store.get_state(wid)
            for t in wf.triggers:
                if t.type == "cron":
                    expr = str(t.config.get("schedule", ""))
                    # "every N": keep the pace across the upgrade. A cron expression starts
                    # counting when the gateway first sees it (this clock stops being updated).
                    every = expr.strip().lower().startswith("every")
                    cron.append({"workflow": wid, "schedule": expr,
                                 "last_at": state["last_cron_at"] if every else None})
            if state["webhook_token"] and any(t.type == "webhook" for t in wf.triggers):
                webhooks.append({"workflow": wid,
                                 "token_sha256": hashlib.sha256(state["webhook_token"].encode()).hexdigest()})
        return {"cron": cron, "webhooks": webhooks}

    async def deliver(self, delivery_id: str, wid: str, kind: str, payload: dict[str, Any],
                      trigger: dict[str, Any] | None = None) -> dict[str, Any]:
        """Start the run of one delivery, once. ``blocked`` carries the ``block_key`` that
        names what has to change before it can run."""
        if self.store.run_by_delivery(delivery_id) is not None:
            return self.delivery_status(delivery_id) or {}

        found = self._runnable(wid)
        if isinstance(found, dict):
            return found
        wf, text = found
        if self._rate_limited(wid):
            return self._blocked(f"rate:{wid}", "rate_limited")
        trigger = trigger or {"type": kind, "event": payload, "depth": 1}
        run_id = self.executor.start(wf, text, trigger, None, delivery_id)
        await self._launch(wf, run_id, False)
        return {"state": "running", "run_id": run_id}

    @staticmethod
    def _blocked(key: str, code: str) -> dict[str, Any]:
        return {"state": "blocked", "block_key": key, "error_code": code}

    def _runnable(self, wid: str) -> tuple[Workflow, str] | dict[str, Any]:
        """The definition to run, or what blocks it."""
        if not self.allowed():
            return self._blocked("policy:can_workflows", "not_allowed")
        try:
            wf, text = self.load(wid)
        except FileNotFoundError:
            return self._blocked(f"workflow:{wid}", "workflow_missing")
        except (ManifestError, ValueError):
            return self._blocked(f"workflow:{wid}", "workflow_invalid")
        if not self.store.get_state(wid)["enabled"]:
            return self._blocked(f"workflow:{wid}", "workflow_disabled")
        return wf, text

    async def retry_delivery(self, delivery_id: str) -> dict[str, Any] | None:
        """Continue a delivery's failed or interrupted run: finished stages do not repeat.
        None = there is no run (the caller delivers it as new)."""
        current = self.delivery_status(delivery_id)
        if current is None:
            return None
        run = self.store.run_by_delivery(delivery_id) or {}
        interrupted = current.get("error_code") == "interrupted"
        if run.get("status") != FAILED and not interrupted:
            return current  # finished, running or waiting for its gate: nothing to retry
        found = self._runnable(run["workflow_id"])
        if isinstance(found, dict):
            return found
        self.executor.resume(found[0], run["id"])
        await self._launch(found[0], run["id"], False)
        return {"state": "running", "run_id": run["id"]}

    def forget_delivery(self, delivery_id: str) -> None:
        """Detach the run, so the same delivery can start a new one ("run from scratch")."""
        self.store.forget_delivery(delivery_id)

    def delivery_status(self, delivery_id: str) -> dict[str, Any] | None:
        run = self.store.run_by_delivery(delivery_id)
        if run is None:
            return None
        out: dict[str, Any] = {"run_id": run["id"]}
        status = run["status"]
        if status == COMPLETED:
            return {**out, "state": "ok"}
        if status == PAUSED:
            return {**out, "state": "waiting"}
        if status == FAILED:
            failed = [e for e in self.store.events(run["id"]) if e["status"] == FAILED and e["error"]]
            last = failed[-1] if failed else {}
            error, marks = str(last.get("error") or ""), last.get("output") or {}
            code = marks.get("error_code") or (error.partition(":")[0] if ":" in error else "failed")
            out |= {"error_code": str(code)[:80], "error": error[:500]}
            if marks.get("block_key"):
                return {**out, "state": "blocked", "block_key": str(marks["block_key"])}
            return {**out, "state": "failed"}
        if run["id"] in self._tasks:
            return {**out, "state": "running"}
        # not finished and nobody executing it: the worker restarted mid-run. Never re-run by
        # itself, the interrupted stage may already have acted.
        return {**out, "state": "failed", "error_code": "interrupted",
                "error": "the worker stopped while this run was executing"}

    async def dispatch_pending(self) -> int:
        """Match queued events against enabled workflows and start runs."""
        if self.queued:
            return 0
        events = self.store.pending_events()
        if not events:
            return 0
        if not self.allowed():
            for ev in events:
                self.store.mark_event(ev["seq"], "DROPPED", "not allowed")
            return 0
        candidates = self._enabled_workflows()
        fired_total = 0
        for ev in events:
            notes: list[str] = []
            if ev["depth"] >= MAX_EVENT_DEPTH:
                self.store.mark_event(ev["seq"], "DROPPED", f"depth>={MAX_EVENT_DEPTH}")
                continue
            fired, deferred = set(ev["fired"]), False
            for wid, wf in candidates:
                if wid in fired or not any(matches(t, ev["kind"], ev["payload"]) for t in wf.triggers):
                    continue
                if ev["origin_wf"] == wid:
                    notes.append(f"{wid}: skipped (caused by itself)")
                    continue
                if self._rate_limited(wid):
                    notes.append(f"{wid}: rate-limited")
                    deferred = True
                    continue
                fired.add(wid)
                try:
                    await self.run(wid, {"type": ev["kind"], "event": ev["payload"], "depth": ev["depth"] + 1})
                    notes.append(f"{wid}: fired")
                    fired_total += 1
                except Exception as e:  # noqa: BLE001
                    log.exception("workflow %s failed to start from event %s", wid, ev["kind"])
                    notes.append(f"{wid}: error {e}")
            if deferred:  # stays NEW: the workflows over the limit run later
                later = (datetime.now(UTC) + timedelta(seconds=_DEFER_S)).strftime("%Y-%m-%dT%H:%M:%SZ")
                self.store.defer_event(ev["seq"], sorted(fired), later, "; ".join(notes))
            else:
                self.store.mark_event(ev["seq"], "DONE", "; ".join(notes) or "no match")
        return fired_total

    def fail_interrupted_runs(self) -> int:
        """Call once at startup, before anything can start a run: whatever is still RUNNING
        lost its executor in a restart. Marked FAILED, never re-run by itself (the stage may
        already have acted); ``resume`` or the event queue's retry continues it."""
        error = "interrupted: the worker stopped while this run was executing"
        # still PENDING = waiting for a slot when the worker stopped: nothing to redo
        self._requeue = [
            run_id for run_id in self.store.run_ids_with_status(PENDING)
            if not ((self.store.get_run(run_id) or {}).get("trigger") or {}).get("test")
        ]
        run_ids = self.store.run_ids_with_status(RUNNING)
        for run_id in run_ids:
            for sid, ev in self.store.stage_states(run_id).items():
                if ev["status"] == RUNNING:
                    self.store.add_event(run_id, sid, FAILED, attempt=ev["attempt"], error=error,
                                         output={**(ev["output"] or {}), "error_code": "interrupted"})
            self.store.set_run_status(run_id, FAILED)
        if run_ids:
            log.warning("%d workflow run(s) were interrupted by a restart", len(run_ids))
        return len(run_ids)

    async def _launch_requeued(self) -> None:
        run_ids, self._requeue = self._requeue, []
        for run_id in run_ids:
            try:
                run = self.store.get_run(run_id) or {}
                wf, _ = self.load(run["workflow_id"])
                self._require_allowed()
                await self._launch(wf, run_id, False)
            except Exception:  # noqa: BLE001 — one broken definition never stops the rest
                log.warning("could not requeue workflow run %s", run_id, exc_info=True)
                self.store.set_run_status(run_id, FAILED)

    def start_dispatcher(self) -> None:
        """Run the outbox dispatcher on the current loop (idempotent)."""
        if self._dispatcher is not None and not self._dispatcher.done():
            return
        self._loop = asyncio.get_running_loop()
        self._loop.create_task(self._launch_requeued())
        self._wake = asyncio.Event()

        async def loop() -> None:
            assert self._wake is not None
            ticks = 0
            while True:
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=5.0)
                except TimeoutError:
                    pass
                self._wake.clear()
                try:
                    await self.dispatch_pending()
                    ticks += 1
                    if ticks % 720 == 0:  # ~hourly at the 5s safety poll
                        self.store.prune_outbox()
                except Exception:  # noqa: BLE001
                    log.exception("workflow dispatcher iteration failed")

        self._dispatcher = asyncio.ensure_future(loop())

    async def stop_dispatcher(self) -> None:
        t, self._dispatcher = self._dispatcher, None
        if t is not None:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass


__all__ = ["WorkflowService", "build_handlers", "definition_hash", "leaf_outputs", "DENIED_TOOLS"]
