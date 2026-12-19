# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Away mode — remote approval of the satellite's desktop-control confirmations.

The satellite asks (`confirm_remote`), the owner decides via web/iOS (`/api/satellite/approvals`)
and the gateway returns `confirm_decision`. Only persistence lives here (table
`desktop_approvals`) and sanitization of the satellite's input, which is NOT trusted.
Args and typed text are never stored: only the truncated `summary`.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from typing import Any

APPROVAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_SUMMARY = 4200  # the WHOLE action (type goes up to 2000 chars): the approver never sees just a prefix
MAX_TTL_S = 5 * 60  # the satellite's expires_at is capped at 5 min ahead
RETENTION_DAYS = 7
OUTCOMES = frozenset(
    {"local_approved", "local_denied", "remote_approved", "remote_denied", "expired", "cancelled"}
)

def now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def iso(dt: _dt.datetime) -> str:
    """Single format (seconds, UTC) — comparable as text in SQL."""
    return dt.astimezone(_dt.UTC).isoformat(timespec="seconds")


def clamp_expiry(raw: Any, at: _dt.datetime) -> str:
    """The satellite's expires_at: invalid ⇒ cap; never beyond 5 min ahead."""
    ceiling = at + _dt.timedelta(seconds=MAX_TTL_S)
    try:
        value = _dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=_dt.UTC)
    except Exception:
        value = ceiling
    return iso(min(value, ceiling))


def sanitize_request(frame: dict[str, Any], at: _dt.datetime) -> dict[str, Any] | None:
    """Validates/truncates a `confirm_remote`; ``None`` = discard."""
    aid = frame.get("id")
    tool = frame.get("tool")
    if not isinstance(aid, str) or not APPROVAL_ID_RE.match(aid):
        return None
    if not isinstance(tool, str) or not tool.startswith("desktop_"):
        return None
    bot = frame.get("bot") if isinstance(frame.get("bot"), dict) else {}
    return {
        "id": aid,
        "call_id": str(frame.get("call_id") or "")[:64],
        "tool": tool[:40],
        "summary": str(frame.get("summary") or "")[:MAX_SUMMARY],
        "bot": {"id": str(bot.get("id") or "")[:64], "name": str(bot.get("name") or "")[:60]},
        "app": str(frame.get("app") or "")[:100],
        "destructive": bool(frame.get("destructive")),
        "expires_at": clamp_expiry(frame.get("expires_at"), at),
    }


def insert(store: Any, device_id: str, user_id: str, req: dict[str, Any]) -> bool:
    """Creates the pending row; ``False`` if the id already exists (dedupe)."""
    at = now()
    with store.write_lock:
        store._conn.execute(
            "DELETE FROM desktop_approvals WHERE created_at < ?",
            (iso(at - _dt.timedelta(days=RETENTION_DAYS)),),
        )
        cur = store._conn.execute(
            "INSERT OR IGNORE INTO desktop_approvals(id, device_id, user_id, call_id, tool,"
            " summary, bot_json, app, destructive, status, created_at, expires_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,'pending',?,?)",
            (
                req["id"], device_id, user_id, req["call_id"], req["tool"], req["summary"],
                json.dumps(req["bot"], ensure_ascii=False), req["app"], int(req["destructive"]),
                iso(at), req["expires_at"],
            ),
        )
        store._conn.commit()
        return cur.rowcount == 1


def close(store: Any, device_id: str, user_id: str, approval_id: str, outcome: str) -> bool:
    """`confirm_remote_done`: closes the row if still pending (from the device itself)."""
    with store.write_lock:
        cur = store._conn.execute(
            "UPDATE desktop_approvals SET status = ?, decided_at = ?"
            " WHERE user_id = ? AND device_id = ? AND id = ? AND status = 'pending'",
            (outcome, iso(now()), user_id, device_id, approval_id),
        )
        store._conn.commit()
        return cur.rowcount == 1


def get(store: Any, user_id: str, approval_id: str) -> dict[str, Any] | None:
    row = store._conn.execute(
        "SELECT * FROM desktop_approvals WHERE user_id = ? AND id = ?", (user_id, approval_id)
    ).fetchone()
    return dict(row) if row else None


def expire_stale(store: Any, user_id: str) -> None:
    """An expired pending row becomes `expired` (lazy, at every listing/decision)."""
    with store.write_lock:
        store._conn.execute(
            "UPDATE desktop_approvals SET status = 'expired', decided_at = ?"
            " WHERE user_id = ? AND status = 'pending' AND expires_at <= ?",
            (iso(now()), user_id, iso(now())),
        )
        store._conn.commit()


def list_pending(store: Any, user_id: str) -> list[dict[str, Any]]:
    rows = store._conn.execute(
        "SELECT * FROM desktop_approvals WHERE user_id = ? AND status = 'pending'"
        " ORDER BY created_at", (user_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_recent(store: Any, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
    rows = store._conn.execute(
        "SELECT * FROM desktop_approvals WHERE user_id = ? AND status != 'pending'"
        " ORDER BY COALESCE(decided_at, created_at) DESC LIMIT ?", (user_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def decide(store: Any, user_id: str, approval_id: str, status: str, decided_by: str) -> bool:
    """Atomic transition pending → remote_*: only ONE concurrent call wins."""
    stamp = iso(now())
    with store.write_lock:
        cur = store._conn.execute(
            "UPDATE desktop_approvals SET status = ?, decided_by = ?, decided_at = ?"
            " WHERE user_id = ? AND id = ? AND status = 'pending' AND expires_at > ?",
            (status, decided_by, stamp, user_id, approval_id, stamp),
        )
        store._conn.commit()
        return cur.rowcount == 1
