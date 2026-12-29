# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Cron triggers as events, so they fire with the user's worker stopped.

Occurrences that passed while nothing was producing are not run by themselves: they are
recorded as one ``missed`` entry, which the owner may run from the queue."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from loom.heartbeat.cron import Schedule, is_due, parse_schedule

from ..backup.boot import schedulers_paused
from ..capabilities import flag_allowed
from .store import EventStore
from .turns import Turn, always

log = logging.getLogger(__name__)

TICK_S = 20.0
LATE_S = 90  # an occurrence this recent still runs: a slow pass is not downtime
_MAX_LOOK_BACK_S = 31 * 86400


def passed(schedule: Schedule, last: float, now: float) -> tuple[list[float], int]:
    """Cron-style occurrences in ``(last, now]``: those recent enough to run, and how many
    older ones were missed (the newest of those is first in the list, as a negative time)."""
    start = max(int(last // 60) + 1, int((now - _MAX_LOOK_BACK_S) // 60))
    due: list[float] = []
    missed, newest_missed = 0, 0.0
    for minute in range(start, int(now // 60) + 1):
        at = minute * 60.0
        if not is_due(schedule, None, datetime.fromtimestamp(at, UTC)):
            continue
        if now - at <= LATE_S:
            due.append(at)
        else:
            missed, newest_missed = missed + 1, at
    return ([-newest_missed] if missed else []) + due, missed


class CronProducer:
    def __init__(self, events: EventStore, users: Any) -> None:
        self._events = events
        self._users = users  # PlatformStore

    async def run_forever(self, turn: Turn = always) -> None:
        while True:
            try:
                with turn() as mine:
                    if mine and not schedulers_paused(self._events.path.parent):
                        self.run_once()
            except Exception:  # noqa: BLE001
                log.exception("cron pass failed")
            await asyncio.sleep(TICK_S)

    def _allowed(self, user_id: str) -> bool:
        user = self._users.get_user(user_id)
        if user is None or user.get("status") != "active":
            return False
        return user.get("role") == "master" or flag_allowed(
            self._users.get_plan(str(user.get("plan_id") or "")), "can_workflows")

    def run_once(self) -> None:
        now = self._events.clock()
        for row in self._events.crons():
            uid, wid, expr, last = row["user_id"], row["workflow_id"], row["schedule"], row["last_at"]
            try:
                schedule = parse_schedule(expr)
            except ValueError:
                continue
            if not self._allowed(uid):
                self._events.set_cron_clock(uid, wid, expr, now)  # nothing piles up meanwhile
                continue
            if schedule.interval_seconds is not None:
                every = schedule.interval_seconds
                if last is not None and now - last < every:
                    continue
                skipped = 0 if last is None else int((now - last) // every) - 1
                self._put(uid, wid, expr, now, missed=skipped)
                clock = now
            else:
                if last is None:  # just declared: starts counting now
                    last = now - LATE_S
                times, missed = passed(schedule, last, now)
                for at in times:
                    self._put(uid, wid, expr, abs(at), missed=missed if at < 0 else 0, missed_only=at < 0)
                clock = now
            self._events.set_cron_clock(uid, wid, expr, clock)

    def _put(self, uid: str, wid: str, expr: str, at: float, *, missed: int = 0,
             missed_only: bool = False) -> None:
        stamp = datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        payload = {"workflow": wid, "schedule": expr, "scheduled_at": stamp, "missed": max(missed, 0),
                   "missed_only": missed_only}
        self._events.put("cron", uid, "due", payload, f"{wid}:{expr}:{stamp}")
