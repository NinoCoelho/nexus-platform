# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Which backups to delete on a destination. :func:`plan` is pure; :func:`apply` deletes."""

from __future__ import annotations

import datetime as _dt
from typing import Any

from . import engine
from .destinations import Destination

DEFAULT_MIN_COPIES = 2
_PERIODS = {
    "keep_daily": lambda d: d.date().isoformat(),
    "keep_weekly": lambda d: "{}-{}".format(*d.isocalendar()[:2]),
    "keep_monthly": lambda d: f"{d.year}-{d.month}",
}


def _when(backup: dict[str, Any]) -> _dt.datetime:
    return _dt.datetime.fromisoformat(backup["created_at"])


def _size(backup: dict[str, Any]) -> int:
    return int(backup.get("size_on_destination") or backup.get("size") or 0)


def plan(
    backups: list[dict[str, Any]],
    policy: dict[str, Any],
    instance_id: str,
    now: _dt.datetime | None = None,
) -> dict[str, Any]:
    """``{"delete": [(backup, reason)], "used_bytes", "over_budget"}`` for one instance.

    Count rules (last/daily/weekly/monthly) are a union; age and volume then override them.
    Pinned backups, the newest ``min_copies`` good ones and other instances are untouchable.
    """
    now = now or _dt.datetime.now(_dt.UTC)
    own = sorted(
        (b for b in backups if str(b.get("key", "")).startswith(instance_id + "/")),
        key=_when,
        reverse=True,
    )
    good = [b for b in own if not b.get("corrupt")]
    min_copies = max(1, int(policy.get("min_copies") or DEFAULT_MIN_COPIES))
    protected = {b["key"] for b in good[:min_copies]} | {b["key"] for b in own if b.get("pinned")}

    keep: set[str] = set()
    counted = False
    if policy.get("keep_last"):
        counted = True
        keep.update(b["key"] for b in good[: int(policy["keep_last"])])
    for rule, bucket in _PERIODS.items():
        if not policy.get(rule):
            continue
        counted = True
        seen: list[str] = []
        for backup in good:  # newest first: the last backup of each period represents it
            period = bucket(_when(backup))
            if period not in seen and len(seen) < int(policy[rule]):
                seen.append(period)
                keep.add(backup["key"])

    delete: list[tuple[dict[str, Any], str]] = []
    remaining: list[dict[str, Any]] = []
    max_age = int(policy.get("max_age_days") or 0)
    for backup in own:
        if backup["key"] in protected:
            remaining.append(backup)
        elif max_age and now - _when(backup) > _dt.timedelta(days=max_age):
            delete.append((backup, "max_age"))
        elif counted and backup["key"] not in keep:
            delete.append((backup, "retention"))
        else:
            remaining.append(backup)

    used = sum(map(_size, remaining))
    limit = int(policy.get("max_bytes") or 0)
    if limit:
        # corrupt ones go first, then oldest first
        for backup in sorted(remaining, key=lambda b: (not b.get("corrupt"), _when(b))):
            if used <= limit:
                break
            if backup["key"] not in protected:
                delete.append((backup, "max_volume"))
                used -= _size(backup)
    return {"delete": delete, "used_bytes": used, "over_budget": bool(limit) and used > limit}


def remove(dest: Destination, key: str) -> None:
    """Sidecar first, so a backup without its archive is never listed."""
    for suffix in (engine.META_SUFFIX, engine.ARCHIVE_SUFFIX):
        dest.delete(key + suffix)
    for suffix in (engine.PIN_SUFFIX, engine.BAD_SUFFIX):
        if key + suffix in dest.list():
            dest.delete(key + suffix)


def apply(dest: Destination, policy: dict[str, Any], instance_id: str) -> dict[str, Any]:
    result = plan(engine.list_backups(dest), policy, instance_id)
    for backup, _reason in result["delete"]:
        remove(dest, backup["key"])
    return result


def free_space(
    dest: Destination, policy: dict[str, Any], instance_id: str, needed: int, available: int
) -> list[str]:
    """Before an upload that does not fit: drop the oldest unprotected backups.

    Only when a volume limit was configured, and only if that actually makes room:
    a disk filled by something else must not cost the history.
    """
    if available >= needed or not policy.get("max_bytes"):
        return []
    squeeze = {**policy, "max_bytes": 1}
    candidates = sorted(
        (b for b, _ in plan(engine.list_backups(dest), squeeze, instance_id)["delete"]), key=_when
    )
    if available + sum(map(_size, candidates)) < needed:
        return []
    removed: list[str] = []
    for backup in candidates:
        if available >= needed:
            break
        remove(dest, backup["key"])
        available += _size(backup)
        removed.append(backup["key"])
    return removed
