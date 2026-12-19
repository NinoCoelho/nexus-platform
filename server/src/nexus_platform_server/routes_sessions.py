# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/api/sessions/overview — aggregated view of the workers' chat sessions.

CHAT sessions live in each user's worker (nexus core, DB under the
user's home); the gateway's auth_sessions table is a different thing. This
endpoint collects the listing from each target user's worker and merges it with the
control plane's usage (usage_events, GROUP BY session_id — PlatformStore.
session_usage), which is what knows tokens/cost/calls per session.

Targets and spawn rule (plan item: never spawn in bulk):
- regular user: only their own worker (ensure ok — it already runs in normal use);
- admin (role "master"): themselves + the workers ALREADY RUNNING for others
  (discovered via supervisor.status(), which does not spawn; ensure on a live
  handle is a no-op). A STOPPED third-party worker is not spawned: its
  sessions do not appear in this listing — the control plane's usage keeps
  counting normally (quota/reports), only the session row disappears.
A worker failure (timeout/off) does not take down the endpoint: it collects with
asyncio.gather(return_exceptions=True) and carries on with the rest.

Fields the core does NOT deliver in the GET /sessions listing (routes/sessions.py)
and the front-end contract requires — filled with the honest minimum:
- last_message_preview: comes from the core (GET /sessions) ⇒ "" if the core doesn't send it;
- running: the listing has no turn flag (probing /turn/active per session
  is not a cheap source) ⇒ always False;
- bot_name: not in the listing, but the worker's GET /bots does provide it —
  resolved best-effort (failure ⇒ None; the front shows "—" and the filter by
  bot_id keeps working).

Timestamps: the core returns unix-seconds (int); the contract asks for a string —
converted to ISO UTC.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import logging
from typing import Any

import httpx
from fastapi import APIRouter, Request

from .auth import Principal
from .errors import ApiProblem

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

# Quick-look query — short timeout (busy_with_turn uses 5s in the same pattern)
_WORKER_TIMEOUT = httpx.Timeout(10.0)

_LIMIT_DEFAULT = 200
_LIMIT_MAX = 500


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def _is_master(principal: Principal) -> bool:
    return principal.role == "master"


def _is_offboarded(store: Any, user_id: str) -> bool:
    user = store.get_user(user_id)
    return bool(user and user.get("status") == "offboarded")


def _iso_ts(value: Any) -> str:
    """Unix-seconds (int/float from the core) → ISO UTC; already-ISO passes through; garbage → ''."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, float)):
        return _dt.datetime.fromtimestamp(value, tz=_dt.UTC).isoformat()
    return str(value)


async def _worker_sessions(handle: Any, limit: int) -> list[dict[str, Any]]:
    """Worker listing: active + archived (the core's listing filters
    archived=False by default — without both calls the front would lose the
    "archived" filter). Lists are disjoint by the flag; defensive dedupe
    preserves relative order (updated_at desc of each list)."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for params in ({"limit": limit}, {"limit": limit, "archived": "true"}):
        try:
            resp = await handle.client.get("/sessions", params=params, timeout=_WORKER_TIMEOUT)
        except Exception as exc:
            raise RuntimeError(f"worker unreachable: {exc}") from exc
        if resp.status_code != 200:
            raise RuntimeError(f"worker /sessions returned {resp.status_code}")
        batch = resp.json()
        if isinstance(batch, dict):  # tolerante a envelope {"sessions": [...]}
            batch = batch.get("sessions", [])
        for row in batch or []:
            if not isinstance(row, dict):
                continue
            sid = str(row.get("id") or "")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            rows.append(row)
    return rows


async def _bot_names(handle: Any) -> dict[str, str]:
    """Map bot_id → name (the worker's GET /bots). Best-effort: failure ⇒ {}
    (bot_name stays None and the front carries on with bot_id)."""
    try:
        resp = await handle.client.get("/bots", timeout=_WORKER_TIMEOUT)
        if resp.status_code != 200:
            return {}
        bots = resp.json()
        if isinstance(bots, dict):
            bots = bots.get("bots", [])
        return {
            str(b.get("id")): str(b.get("name") or "")
            for b in bots or []
            if isinstance(b, dict) and b.get("id")
        }
    except Exception:
        return {}


async def _collect_user(supervisor: Any, user_id: str, limit: int) -> list[dict[str, Any]]:
    """Raw rows of one user (ensure + 3 calls to the worker). Raises if
    the worker does not come up or does not respond — the caller isolates per user."""
    handle = await supervisor.ensure(user_id)
    sessions = await _worker_sessions(handle, limit)
    bots = await _bot_names(handle)
    out: list[dict[str, Any]] = []
    for s in sessions:
        bot_id = s.get("project_id")
        out.append(
            {
                "session_id": str(s.get("id") or ""),
                "bot_id": str(bot_id) if bot_id else None,
                "bot_name": bots.get(str(bot_id)) if bot_id else None,
                "title": str(s.get("title") or ""),
                # preview comes from the core listing (last user text);
                # turn flag stays out (see module docstring)
                "last_message_preview": str(s.get("last_message_preview") or ""),
                "created_at": _iso_ts(s.get("created_at")),
                "last_activity": _iso_ts(s.get("updated_at")),
                "archived": bool(s.get("archived")),
                "running": False,
            }
        )
    return out


@router.get("/sessions/overview")
async def sessions_overview(request: Request, limit: int = _LIMIT_DEFAULT) -> dict[str, Any]:
    """Contract pinned with the front (web/src/apiSessions.ts) — do not deviate without
    updating both sides: {"sessions": [...]} ordered by last_activity
    desc; admin sees everyone's, non-admin sees their own."""
    principal = _principal(request)
    limit = max(1, min(_LIMIT_MAX, int(limit)))
    platform = request.app.state.platform
    store = platform.store
    supervisor = platform.supervisor

    # targets: the user themself always; admin adds the already-running workers
    targets = [principal.user_id]
    if _is_master(principal):
        for row in supervisor.status():
            uid = str(row.get("user_id") or "")
            if uid and uid not in targets and not _is_offboarded(store, uid):
                targets.append(uid)

    usage = store.session_usage(user_id=None if _is_master(principal) else principal.user_id)
    emails = {str(u["id"]): str(u["email"]) for u in store.list_users()}

    # one worker off/timeout drops only that user from the listing
    results = await asyncio.gather(
        *(_collect_user(supervisor, uid, limit) for uid in targets),
        return_exceptions=True,
    )
    merged: list[dict[str, Any]] = []
    for uid, result in zip(targets, results):
        if isinstance(result, BaseException):
            log.warning("sessions/overview: worker of %s unavailable: %s", uid, result)
            continue
        for row in result:
            row["user_id"] = uid
            row["email"] = emails.get(uid, "")
            agg = usage.get(row["session_id"])
            row["tokens"] = int(agg["tokens"]) if agg else 0
            row["cost_usd"] = float(agg["cost_usd"]) if agg else 0.0
            row["calls"] = int(agg["calls"]) if agg else 0
            merged.append(row)

    # ISO UTC sorts lexicographically — sort directly, no parse
    merged.sort(key=lambda r: r["last_activity"], reverse=True)
    return {"sessions": merged[:limit]}
