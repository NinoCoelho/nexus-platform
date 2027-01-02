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
from .model import Stage, Workflow, error_branches, handler_for, topo_order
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
        branches = error_branches(wf)
        for sid in order:
            if only and sid != only:
                continue
            if not only and sid in branches:
                continue  # runs only from _handle_failure
            stage = wf.stage(sid)
            st = self.store.stage_states(run_id).get(sid)
            if st and st["status"] in (COMPLETED, SKIPPED):
                continue
            if st and st["status"] == PAUSED:
                self.store.set_run_status(run_id, PAUSED)
                return PAUSED
            if st and st["status"] == FAILED:
                # Failed and not re-armed: the run stays failed until resume() re-arms it,
                # unless a handler already dealt with it (or still has to).
                outcome = FAILED
            else:
                outcome = await self._step(stage, run_id, self._ctx(run_id, run), test=test, only=only)
            if outcome == PAUSED:
                self.store.set_run_status(run_id, PAUSED)
                return PAUSED
            if outcome == FAILED:
                if not only and await self._handle_failure(wf, run_id, sid, run, order, test):
                    continue
                await self._rollback(wf, run_id, self._ctx(run_id, run))
                return self._finish(run_id, FAILED, branches, only)
        return self._finish(run_id, COMPLETED, branches, only)

    def _finish(self, run_id: str, status: str, branches: dict[str, set[str]], only: str | None) -> str:
        if not only:  # error branches that were never needed
            states = self.store.stage_states(run_id)
            for sid in branches:
                if states.get(sid, {}).get("status") in (None, PENDING):
                    self.store.add_event(run_id, sid, SKIPPED)
        self.store.set_run_status(run_id, status)
        return status

    async def _step(self, stage: Stage, run_id: str, ctx: dict[str, Any], *, test: bool, only: str | None) -> str:
        """Run one stage unless its condition (or a test pin) settles it."""
        env = {"payload": ctx["payload"], "trigger": ctx["trigger"]}
        if stage.run_if is not None and not evaluate(str(stage.run_if), env):
            self.store.add_event(run_id, stage.id, SKIPPED)
            return SKIPPED
        if test and stage.id != only and isinstance(stage.config.get("pin"), dict):
            # Test run (the explicitly targeted stage always really executes): the pinned mapping becomes the stage output without executing anything.
            self.store.add_event(run_id, stage.id, COMPLETED, attempt=1, output=dict(stage.config["pin"]))
            return COMPLETED
        return await self._run_stage(stage, run_id, ctx)

    async def _handle_failure(
        self, wf: Workflow, run_id: str, failed: str, run: dict[str, Any], order: list[str], test: bool,
    ) -> bool:
        """Run the error branch covering ``failed``. True = the failure is dealt with, go on.

        The outcome is written back on the failed stage, so resuming does not run the branch twice."""
        handler = handler_for(wf, failed)
        if handler is None:
            return False
        ev = self.store.stage_states(run_id)[failed]
        out = ev.get("output") or {}
        if "handled" in out:
            return bool(out["handled"])
        message = str(ev.get("error") or "")
        error = {
            "stage": failed,
            "code": str(out.get("error_code") or (message.partition(":")[0] if ":" in message else "failed")),
            "message": message,
        }
        branches = error_branches(wf)
        ok = True
        for sid in order:
            if handler.id not in branches.get(sid, ()):
                continue
            ctx = self._ctx(run_id, run)
            ctx["payload"]["error"] = error
            if await self._step(wf.stage(sid), run_id, ctx, test=test, only=None) == FAILED:
                ok = False
                break
        handled = ok and handler.handled
        # Last FAILED event of the run again: the failure notice and the queue read the original error.
        self.store.add_event(run_id, failed, FAILED, attempt=ev.get("attempt") or 1, error=message,
                             output={**out, "handled": handled})
        return handled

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
        failed = [sid for sid, ev in states.items() if ev["status"] in (FAILED, ROLLED_BACK) and sid not in paused
                  and not (ev.get("output") or {}).get("handled")]  # a handled failure is not run again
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
        # only the branches of what runs again: the record of a handled failure's branch stays
        again = {h.id for sid in rearm if (h := handler_for(wf, sid)) is not None}
        rearm |= {sid for sid, roots in error_branches(wf).items() if sid in states and roots & again}
        for sid in rearm:
            self.store.add_event(run_id, sid, PENDING)
        # Stages rolled back must run again too; PENDING is neither done nor failed.
