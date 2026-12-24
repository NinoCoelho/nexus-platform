"""Retention rules and the automatic schedule (pure functions)."""

from __future__ import annotations

import datetime as dt

from nexus_platform_server.backup import retention, schedule

NOW = dt.datetime(2026, 12, 24, 12, 0, tzinfo=dt.UTC)


def _b(days: int, size: int = 100, instance: str = "me", **extra):
    created = (NOW - dt.timedelta(days=days)).isoformat()
    key = f"{instance}/{days:04d}"
    return {"key": key, "backup_id": key, "created_at": created, "size": size, **extra}


def _deleted(backups, policy):
    result = retention.plan(backups, policy, "me", NOW)
    return sorted(int(b["key"].split("/")[1]) for b, _ in result["delete"])


def test_no_policy_keeps_everything() -> None:
    assert _deleted([_b(d) for d in range(30)], {}) == []


def test_keep_last_and_max_age() -> None:
    backups = [_b(d) for d in range(6)]
    assert _deleted(backups, {"keep_last": 3}) == [3, 4, 5]
    assert _deleted(backups, {"max_age_days": 4}) == [5]


def test_gfs_union() -> None:
    backups = [_b(d) for d in range(0, 90)]
    kept = 90 - len(_deleted(backups, {"keep_daily": 7, "keep_monthly": 3, "min_copies": 1}))
    assert 9 <= kept <= 10  # 7 days plus the newest of the two earlier months


def test_volume_limit_removes_oldest_first_and_beats_keep_rules() -> None:
    backups = [_b(d) for d in range(6)]
    assert _deleted(backups, {"keep_last": 6, "max_bytes": 350}) == [3, 4, 5]


def test_protections_beat_the_volume_limit() -> None:
    backups = [_b(0, corrupt=True), _b(1), _b(2), _b(3, pinned=True), _b(4), _b(9, instance="x")]
    result = retention.plan(backups, {"max_bytes": 1, "min_copies": 2}, "me", NOW)
    gone = {b["key"] for b, _ in result["delete"]}
    assert gone == {"me/0000", "me/0004"}  # the two newest good ones, the pinned, others stay
    assert result["over_budget"]


def test_min_copies_beats_age() -> None:
    assert _deleted([_b(100), _b(200), _b(300)], {"max_age_days": 30}) == [300]


def test_schedule_daily_due_once_per_slot() -> None:
    cfg = schedule.validate({"enabled": True, "time": "03:00", "timezone": "UTC"})
    assert schedule.is_due(cfg, {}, NOW)
    today = NOW.replace(hour=3, minute=5).isoformat()
    assert not schedule.is_due(cfg, {"last_attempt_at": today}, NOW)
    yesterday = (NOW - dt.timedelta(days=1)).isoformat()
    assert schedule.is_due(cfg, {"last_attempt_at": yesterday}, NOW)
    assert schedule.next_run(cfg, {"last_attempt_at": today}, NOW).day == 25


def test_schedule_retries_failures_and_respects_disabled() -> None:
    cfg = schedule.validate({"enabled": True, "frequency": "weekly"})
    failed = {"last_attempt_at": (NOW - dt.timedelta(hours=2)).isoformat(), "last_error": "x"}
    assert schedule.is_due(cfg, failed, NOW)
    assert not schedule.is_due({**cfg, "enabled": False}, failed, NOW)
    assert schedule.is_stale(
        cfg, {"last_success_at": (NOW - dt.timedelta(days=30)).isoformat()}, NOW
    )
