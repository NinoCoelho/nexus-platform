# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""When the automatic backup is due. Pure functions over ``settings.schedule``."""

from __future__ import annotations

import datetime as _dt
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import BackupError

FREQUENCIES = ("hours", "daily", "weekly", "monthly")
_RETRY_AFTER = _dt.timedelta(hours=1)


def validate(raw: dict[str, Any]) -> dict[str, Any]:
    out = {
        "enabled": bool(raw.get("enabled", False)),
        "frequency": str(raw.get("frequency", "daily")),
        "every_hours": int(raw.get("every_hours", 6)),
        "time": str(raw.get("time", "03:00")),
        "weekday": int(raw.get("weekday", 0)),  # 0 = Monday
        "day": int(raw.get("day", 1)),
        "timezone": str(raw.get("timezone", "UTC")),
        "destinations": [str(d) for d in raw.get("destinations", [])],
    }
    try:
        _dt.time.fromisoformat(out["time"])
        ZoneInfo(out["timezone"])
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise BackupError(f"invalid schedule: {exc}") from exc
    if (
        out["frequency"] not in FREQUENCIES
        or not 1 <= out["every_hours"] <= 168
        or not 0 <= out["weekday"] <= 6
        or not 1 <= out["day"] <= 28
    ):
        raise BackupError("invalid schedule")
    return out


def period(schedule: dict[str, Any]) -> _dt.timedelta:
    frequency = schedule.get("frequency", "daily")
    if frequency == "hours":
        return _dt.timedelta(hours=int(schedule.get("every_hours", 6)))
    return _dt.timedelta(days={"daily": 1, "weekly": 7, "monthly": 31}[frequency])


def last_slot(schedule: dict[str, Any], now: _dt.datetime) -> _dt.datetime:
    """Most recent calendar slot at or before ``now`` (daily/weekly/monthly)."""
    local = now.astimezone(ZoneInfo(schedule.get("timezone", "UTC")))
    at = _dt.time.fromisoformat(schedule.get("time", "03:00"))
    day = local.date()
    for _ in range(63):
        slot = _dt.datetime.combine(day, at, tzinfo=local.tzinfo)
        matches = {
            "daily": True,
            "weekly": day.weekday() == int(schedule.get("weekday", 0)),
            "monthly": day.day == int(schedule.get("day", 1)),
        }[schedule.get("frequency", "daily")]
        if matches and slot <= local:
            return slot
        day -= _dt.timedelta(days=1)
    raise BackupError("invalid schedule")


def is_due(schedule: dict[str, Any], state: dict[str, Any], now: _dt.datetime) -> bool:
    if not schedule.get("enabled"):
        return False
    attempt = state.get("last_attempt_at")
    if not attempt:
        return True
    attempted = _dt.datetime.fromisoformat(attempt)
    if state.get("last_error") and now - attempted >= _RETRY_AFTER:
        return True
    if schedule.get("frequency") == "hours":
        # the timer ticks hourly; a few minutes of slack avoids drifting one tick
        return now - attempted >= period(schedule) - _dt.timedelta(minutes=5)
    return attempted < last_slot(schedule, now)


def next_run(
    schedule: dict[str, Any], state: dict[str, Any], now: _dt.datetime
) -> _dt.datetime | None:
    if not schedule.get("enabled"):
        return None
    if is_due(schedule, state, now):
        return now
    if schedule.get("frequency") == "hours":
        return _dt.datetime.fromisoformat(state["last_attempt_at"]) + period(schedule)
    probe = last_slot(schedule, now) + _dt.timedelta(hours=1)
    current = last_slot(schedule, now)
    while last_slot(schedule, probe) == current:
        probe += _dt.timedelta(hours=1)
    return last_slot(schedule, probe)


def is_stale(schedule: dict[str, Any], state: dict[str, Any], now: _dt.datetime) -> bool:
    success = state.get("last_success_at")
    if not schedule.get("enabled") or not success:
        return False
    return now - _dt.datetime.fromisoformat(success) > 2 * period(schedule)
