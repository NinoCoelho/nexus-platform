# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Workflow executor: deterministic topological run over the stage ledger.

Stage behaviour is injected through ``handlers`` (type -> async callable), so
the engine stays independent of agents/tools/MCP and is trivially testable.
A handler returns an output dict, or raises :class:`GatePending` to pause the
run for a human. All state is in the store, so ``execute`` is re-entrant:
calling it again after a restart/resume continues where the ledger left off.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from .expr import evaluate
from .model import Stage, Workflow, topo_order
from .store import (
    COMPLETED, FAILED, PAUSED, PENDING, ROLLED_BACK, RUNNING, SKIPPED, WorkflowStore,
)

log = logging.getLogger(__name__)

Handler = Callable[[Stage, dict[str, Any]], Awaitable[dict[str, Any]]]


class StageError(RuntimeError):
    """A stage failure that carries partial ``output`` (e.g. the agent's session id) so the
    run inspector can still link to what happened. The output is stored on the FAILED event only;
    downstream stages never see it (``outputs()`` reads COMPLETED events)."""

    def __init__(self, message: str, output: dict[str, Any] | None = None, *,
                 retryable: bool = True) -> None:
        super().__init__(message)
        self.output = output
        # False: the stage already acted, so ``retry.max_attempts`` must not repeat it.
        self.retryable = retryable


class GatePending(Exception):
    """Raised by a gate handler: pause the run until ``resume`` supplies an answer."""

    def __init__(self, prompt: str = "", schema: dict[str, Any] | None = None) -> None:
        super().__init__(prompt)
        self.prompt = prompt
        self.schema = schema or {}


TRIGGER_ONLY = "@trigger"  # `only` value: record the trigger, execute no stage


def definition_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class Executor:
    def __init__(
        self,
        store: WorkflowStore,
        handlers: dict[str, Handler],
        *,
        rollback_handler: Handler | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.store = store
        self.handlers = handlers
        self.rollback_handler = rollback_handler
        self._sleep = sleep

    def start(self, wf: Workflow, def_text: str, trigger: dict[str, Any] | None = None, owner: str | None = None,
              delivery_id: str | None = None) -> str:
        return self.store.create_run(wf.id, definition_hash(def_text), trigger or {}, owner, delivery_id)

    def _ctx(self, run_id: str, run: dict[str, Any]) -> dict[str, Any]:
        trigger = run["trigger"]
        return {
            "run_id": run_id,
            "workflow_id": run["workflow_id"],
            "depth": int(trigger.get("depth", 0) or 0),
            "trigger": trigger,
            "payload": {"outputs": self.store.outputs(run_id)},
        }

    async def execute(self, wf: Workflow, run_id: str) -> str:
        """Advance the run as far as possible. Returns the run status."""
        run = self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        order = topo_order(wf)
        if order is None:
            raise ValueError("workflow has a dependency cycle")
        self.store.set_run_status(run_id, RUNNING)
        test = bool((run["trigger"] or {}).get("test"))
        only = (run["trigger"] or {}).get("only")  # single-stage test: skip every other stage silently
        if test and only and only != TRIGGER_ONLY:
            # Isolated test: upstream outputs come from `seed` (real outputs of an earlier run),
            # falling back to the stage pins. Skipped stages never run.
            seed = (run["trigger"] or {}).get("seed")
            seed = seed if isinstance(seed, dict) else {}
            for s0 in wf.stages:
                if s0.id == only:
                    continue
                if isinstance(seed.get(s0.id), dict):
                    self.store.add_event(run_id, s0.id, COMPLETED, attempt=1, output=dict(seed[s0.id]))
                elif isinstance(s0.config.get("pin"), dict):
                    self.store.add_event(run_id, s0.id, COMPLETED, attempt=1, output=dict(s0.config["pin"]))
        for sid in order:
            if only and sid != only:
                continue
            stage = wf.stage(sid)
            st = self.store.stage_states(run_id).get(sid)
            if st and st["status"] in (COMPLETED, SKIPPED):
                continue
            if st and st["status"] == PAUSED:
                self.store.set_run_status(run_id, PAUSED)
                return PAUSED
            ctx = self._ctx(run_id, run)
            if st and st["status"] == FAILED:
                # Failed and not re-armed: the run stays failed until resume() re-arms it.
                self.store.set_run_status(run_id, FAILED)
                return FAILED
            env = {"payload": ctx["payload"], "trigger": ctx["trigger"]}
            if stage.run_if is not None and not evaluate(str(stage.run_if), env):
                self.store.add_event(run_id, sid, SKIPPED)
                continue
            if test and sid != only and isinstance(stage.config.get("pin"), dict):
                # Test run (the explicitly targeted stage always really executes): the pinned mapping becomes the stage output without executing anything.
                self.store.add_event(run_id, sid, COMPLETED, attempt=1, output=dict(stage.config["pin"]))
                continue
            outcome = await self._run_stage(stage, run_id, ctx)
            if outcome == PAUSED:
                self.store.set_run_status(run_id, PAUSED)
                return PAUSED
            if outcome == FAILED:
                await self._rollback(wf, run_id, ctx)
                self.store.set_run_status(run_id, FAILED)
                return FAILED
        self.store.set_run_status(run_id, COMPLETED)
        return COMPLETED

    async def _run_stage(self, stage: Stage, run_id: str, ctx: dict[str, Any]) -> str:
        handler = self.handlers.get(stage.type)
        if handler is None:
            self.store.add_event(run_id, stage.id, FAILED, error=f"no handler for stage type {stage.type!r}")
            return FAILED
        last_err = ""
        last_out: dict[str, Any] | None = None
        attempt = 0
        for attempt in range(1, stage.retry.max_attempts + 1):
            self.store.add_event(run_id, stage.id, RUNNING, attempt=attempt)
            try:
                out = await handler(stage, ctx)
            except GatePending as g:
                self.store.add_event(
                    run_id, stage.id, PAUSED, attempt=attempt,
                    output={"prompt": g.prompt, "schema": g.schema},
                )
                return PAUSED
            except Exception as e:  # noqa: BLE001 - stage failure is data, not a crash
                last_err = f"{type(e).__name__}: {e}"
                last_out = getattr(e, "output", None)
                log.warning("workflow %s stage %s attempt %d failed: %s", run_id, stage.id, attempt, last_err)
                if not getattr(e, "retryable", True):
                    break
                if attempt < stage.retry.max_attempts:
                    self.store.add_event(run_id, stage.id, FAILED, attempt=attempt, error=last_err, output=last_out)
                    if stage.retry.backoff_s:
                        await self._sleep(stage.retry.backoff_s * attempt)
                continue
            self.store.add_event(run_id, stage.id, COMPLETED, attempt=attempt, output=out or {})
            return COMPLETED
        self.store.add_event(run_id, stage.id, FAILED, attempt=attempt, error=last_err, output=last_out)
        return FAILED

    async def _rollback(self, wf: Workflow, run_id: str, ctx: dict[str, Any]) -> None:
        """Undo completed stages that declare a rollback, newest first."""
        if self.rollback_handler is None:
            return
        done = [
            sid for sid, ev in sorted(self.store.stage_states(run_id).items(), key=lambda kv: kv[1]["seq"], reverse=True)
            if ev["status"] == COMPLETED
        ]
        for sid in done:
            stage = wf.stage(sid)
            if not stage.rollback:
                continue
            try:
                await self.rollback_handler(stage, ctx)
                self.store.add_event(run_id, sid, ROLLED_BACK)
            except Exception as e:  # noqa: BLE001
                self.store.add_event(run_id, sid, FAILED, error=f"rollback failed: {e}")

    def resume(self, wf: Workflow, run_id: str, *, answer: dict[str, Any] | None = None) -> None:
        """Re-arm a paused/failed run (call ``execute`` afterwards).

        - A PAUSED gate is completed with ``answer``.
        - A FAILED stage and every stage downstream of it go back to PENDING.
        """
        states = self.store.stage_states(run_id)
        paused = [sid for sid, ev in states.items() if ev["status"] == PAUSED]
        for sid in paused:
            self.store.add_event(run_id, sid, COMPLETED, output=answer or {})
        failed = [sid for sid, ev in states.items() if ev["status"] in (FAILED, ROLLED_BACK) and sid not in paused]
        if not failed:
            return
        rearm = set(failed)
        changed = True
        while changed:
            changed = False
            for s in wf.stages:
                if s.id not in rearm and rearm & set(s.run_after):
                    rearm.add(s.id)
                    changed = True
        for sid in rearm:
            self.store.add_event(run_id, sid, PENDING)
        # Stages rolled back must run again too; PENDING is neither done nor failed.
