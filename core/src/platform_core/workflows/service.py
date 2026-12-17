"""WorkflowService: vault-backed definitions + run orchestration + triggers.

Definitions are ``workflows/<id>.yaml`` files in the vault (source of truth;
human/agent editable, synced, versioned by vault_history). Activation, webhook
tokens and cron bookkeeping are runtime state in the SQLite store.

Side effects are injected (``tool_call``, ``agent_turn``) so the service has no
dependency on the server lifespan and is unit-testable.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .executor import Executor, GatePending, Handler, definition_hash
from .expr import render
from .model import ManifestError, Stage, Workflow, load_yaml
from .store import WorkflowStore

log = logging.getLogger(__name__)

WORKFLOW_DIR = "workflows"
ToolCall = Callable[[str, dict[str, Any]], Awaitable[str]]
AgentTurn = Callable[[str, dict[str, Any]], Awaitable[str]]

# Unattended runs can never answer HITL prompts, and these would let a stored
# (possibly agent-authored) manifest reach interactive or privileged surfaces.
DENIED_TOOLS = frozenset({
    "terminal", "ask_user", "browser", "page", "site_credentials",
    "skill_manage", "notify_user", "edit_profile", "workflow_manage",
})


def build_handlers(tool_call: ToolCall | None, agent_turn: AgentTurn | None) -> dict[str, Handler]:
    def env(ctx: dict[str, Any]) -> dict[str, Any]:
        return {"payload": ctx["payload"], "trigger": ctx["trigger"]}

    async def tool(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        name = str(stage.config["tool"])
        if name in DENIED_TOOLS:
            raise PermissionError(f"tool {name!r} is not allowed in workflows")
        if tool_call is None:
            raise RuntimeError("tool execution is not wired")
        args = render(stage.config.get("args") or {}, env(ctx))
        return {"result": await tool_call(name, args)}

    async def agent(stage: Stage, ctx: dict[str, Any]) -> dict[str, Any]:
        if agent_turn is None:
            raise RuntimeError("agent execution is not wired")
        goal = render(str(stage.config["goal"]), env(ctx))
        return {"text": await agent_turn(goal, ctx)}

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

    return {"tool": tool, "agent": agent, "gate": gate, "branch": branch, "wait": wait}


class WorkflowService:
    def __init__(
        self,
        store: WorkflowStore,
        vault_root: Callable[[], Path],
        *,
        tool_call: ToolCall | None = None,
        agent_turn: AgentTurn | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        allowed: Callable[[], bool] = lambda: True,
    ) -> None:
        self.store = store
        # Group permission (``can_workflows``), re-read on every call so that
        # revoking it stops cron/webhook/manual runs on the next tick, no respawn.
        self.allowed = allowed
        self._vault_root = vault_root
        self.executor = Executor(store, build_handlers(tool_call, agent_turn), sleep=sleep)
        self._tasks: dict[str, asyncio.Task[Any]] = {}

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
            load_yaml(text)
        except ManifestError as e:
            return e.errors
        return []

    def save(self, wid: str, text: str) -> Workflow:
        """Validate then write via the vault (hooks, history). Invalid text is refused."""
        wf = load_yaml(text)
        if wf.id != wid:
            raise ManifestError([f"id {wf.id!r} must equal file name {wid!r}"])
        from .. import vault

        vault.write_file(f"{WORKFLOW_DIR}/{wid}.yaml", text)
        if self.store.get_state(wid)["enabled"]:
            self._sync_webhook_token(wf)
        return wf

    def delete(self, wid: str) -> None:
        from .. import vault

        vault.delete(f"{WORKFLOW_DIR}/{wid}.yaml")
        self.store.delete_state(wid)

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
        return self.store.get_state(wid)

    # -- runs ---------------------------------------------------------------

    async def run(
        self,
        wid: str,
        trigger: dict[str, Any] | None = None,
        owner: str | None = None,
        *,
        wait: bool = False,
    ) -> dict[str, Any]:
        self._require_allowed()
        wf, text = self.load(wid)
        run_id = self.executor.start(wf, text, trigger or {"type": "manual"}, owner)
        coro = self.executor.execute(wf, run_id)
        if wait:
            return {"run_id": run_id, "status": await coro}
        task = asyncio.ensure_future(self._guard(coro, run_id))
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t, r=run_id: self._tasks.pop(r, None))
        return {"run_id": run_id, "status": "RUNNING"}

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
        coro = self.executor.execute(wf, run_id)
        if wait:
            return {"run_id": run_id, "status": await coro}
        task = asyncio.ensure_future(self._guard(coro, run_id))
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t, r=run_id: self._tasks.pop(r, None))
        return {"run_id": run_id, "status": "RUNNING"}

    def status(self, run_id: str) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        stages = {
            sid: {k: ev[k] for k in ("status", "attempt", "error", "ts")}
            for sid, ev in self.store.stage_states(run_id).items()
        }
        return {**{k: run[k] for k in ("id", "workflow_id", "status", "created_at", "updated_at")}, "stages": stages}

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

        if not self.allowed():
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


__all__ = ["WorkflowService", "build_handlers", "definition_hash", "DENIED_TOOLS"]
