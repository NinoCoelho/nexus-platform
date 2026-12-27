# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Turn-runner for user heartbeats.

Loom's ``HeartbeatScheduler`` fires driver events, but the platform wired a
noop ``run_fn`` — events were detected and dropped. This subclass replaces
``_invoke_agent``: every event from a *user* heartbeat starts a real agent
turn in a hidden session (``origin.kind = "heartbeat"``) via
``run_background_turn``, following the same recipe as workflow ``agent_turn``.

Why the turn is detached from the scheduler: loom wraps ``check()`` **and**
``_invoke_agent`` in a single ``wait_for(driver_timeout)`` (300 s), so an
in-place turn would be cut off mid-flight. Detaching means the scheduler's
in-flight guard clears as soon as ``check()`` returns, so this class keeps a
per-heartbeat lock — events of the same heartbeat run strictly in sequence,
never concurrently — and a small pending cap drops events (logged as
``skipped``) when a heartbeat fires faster than its turns finish.

Bundled drivers (``heartbeat_drivers/``) do their own work and must never
receive a turn — even if one ever emits events, they are ignored here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any

from loom.heartbeat import HeartbeatScheduler
from loom.heartbeat.scheduler import _format_event

from ..heartbeat_drivers import DRIVERS_DIR

log = logging.getLogger(__name__)

# Per heartbeat: 1 turn running + 1 queued. Beyond that, events are dropped
# instead of piling up unbounded token cost while earlier turns still run.
MAX_PENDING_TURNS_PER_HEARTBEAT = 2


def _stub_turn() -> Any:
    from loom.loop import AgentTurn

    return AgentTurn(reply="", input_tokens=0, output_tokens=0, tool_calls=0)


class PlatformHeartbeatScheduler(HeartbeatScheduler):
    """Loom scheduler that turns user-heartbeat events into agent turns."""

    def __init__(
        self,
        registry: Any,
        store: Any,
        *,
        sessions: Any,
        agent: Any,
        log_store: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(registry, store, run_fn=_noop_run_fn, **kwargs)
        # Never pass the platform SessionStore as loom's ``sessions=``: the
        # APIs differ (loom expects its own get_or_create/replace_history
        # semantics). The subclass manages its own sessions.
        self.sessions = None
        self._platform_sessions = sessions
        self._agent = agent
        self._log_store = log_store
        self._turn_tasks: set[asyncio.Task] = set()
        self._turn_locks: dict[str, asyncio.Lock] = {}
        self._pending: dict[str, int] = {}

    # ------------------------------------------------------------------
    # dispatch
    # ------------------------------------------------------------------

    def _is_bundled(self, record: Any) -> bool:
        try:
            Path(str(getattr(record, "source_dir", ""))).resolve().relative_to(
                Path(DRIVERS_DIR).resolve()
            )
            return True
        except (ValueError, OSError):
            return False

    async def _invoke_agent(self, record: Any, event: Any) -> Any:
        if self._is_bundled(record):
            return _stub_turn()
        pending = self._pending.get(record.id, 0)
        if pending >= MAX_PENDING_TURNS_PER_HEARTBEAT:
            log.warning(
                "heartbeat %r: dropping event %r — %d turn(s) already running/queued",
                record.id, event.name, pending,
            )
            self._log_event(record, event, status="skipped",
                            error="event dropped: previous turns still running")
            return _stub_turn()
        self._pending[record.id] = pending + 1
        task = asyncio.create_task(
            self._run_turn(record, event),
            name=f"heartbeat-turn-{record.id}",
        )
        self._turn_tasks.add(task)
        task.add_done_callback(self._turn_tasks.discard)
        return _stub_turn()

    async def _run_turn(self, record: Any, event: Any) -> None:
        from .services.background_turn import run_background_turn

        lock = self._turn_locks.setdefault(record.id, asyncio.Lock())
        started = time.monotonic()
        log_id = None
        session_id = None
        error: str | None = None
        try:
            async with lock:
                try:
                    session = self._platform_sessions.create(
                        context=f"Heartbeat {record.name} — {event.name}",
                        origin={"kind": "heartbeat", "source": record.id},
                    )
                    session_id = getattr(session, "id", None) or session["id"]
                    self._platform_sessions.mark_hidden(session_id, True)
                except Exception as exc:
                    error = f"failed to create heartbeat session: {exc}"
                    log.exception("heartbeat %r: session creation failed", record.id)
                if self._log_store is not None:
                    try:
                        log_id = self._log_store.log_fire(
                            heartbeat_id=record.id,
                            event_id=str(getattr(event, "name", "") or "event"),
                            event_title=str(getattr(event, "name", "") or ""),
                            session_id=session_id,
                            event_type="heartbeat",
                        )
                    except Exception:
                        log.exception("heartbeat %r: fire-log write failed", record.id)
                if error is None and session_id is not None:
                    seed = (
                        f"{(getattr(record, 'instructions', '') or '').strip()}\n\n"
                        f"---\n\n{_format_event(record, event)}"
                    ).strip()
                    try:
                        result = await run_background_turn(
                            session_id=session_id,
                            seed_message=seed,
                            agent_=self._agent,
                            store=self._platform_sessions,
                            history_override=[],
                            job_type="heartbeat",
                            job_label=f"heartbeat: {record.name}",
                        )
                        # run_background_turn swallows agent-loop crashes into
                        # the TurnResult — surface them in the fire log.
                        status = getattr(result, "status", "done")
                        if status != "done":
                            error = (
                                getattr(result, "error_note", None)
                                or f"turn ended with status {status!r}"
                            )
                    except asyncio.CancelledError:
                        if self._log_store is not None and log_id is not None:
                            try:
                                self._log_store.update_status(
                                    log_id, status="failed", error="cancelled",
                                )
                            except Exception:
                                log.exception(
                                    "heartbeat %r: fire-log cancel update failed",
                                    record.id,
                                )
                        raise
                    except Exception as exc:
                        error = str(exc)
                        log.exception("heartbeat %r: turn failed", record.id)
                if self._log_store is not None and log_id is not None:
                    try:
                        self._log_store.update_status(
                            log_id,
                            status="failed" if error else "done",
                            error=error,
                            duration_ms=int((time.monotonic() - started) * 1000),
                        )
                    except Exception:
                        log.exception(
                            "heartbeat %r: fire-log status update failed", record.id,
                        )
        finally:
            self._pending[record.id] = max(0, self._pending.get(record.id, 1) - 1)

    def _log_event(
        self,
        record: Any,
        event: Any,
        *,
        status: str,
        error: str | None = None,
    ) -> None:
        if self._log_store is None:
            return
        try:
            log_id = self._log_store.log_fire(
                heartbeat_id=record.id,
                event_id=str(getattr(event, "name", "") or "event"),
                event_title=str(getattr(event, "name", "") or ""),
                event_type="heartbeat",
            )
            self._log_store.update_status(log_id, status=status, error=error)
        except Exception:
            log.exception("heartbeat %r: fire-log write failed", record.id)

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def stop(self) -> None:
        super().stop()
        for task in list(self._turn_tasks):
            task.cancel()


async def _noop_run_fn(instructions: str, messages: Any) -> Any:
    """The subclass never calls ``run_fn`` (``_invoke_agent`` is overridden)."""
    return _stub_turn()
