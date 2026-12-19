# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Away mode — the owner approves/denies the satellite desktop's confirmations through the gateway.

Approving requires the account PASSWORD every time (reauthenticate, same attempt budget
as login); denying and stopping (`desktop-halt`) do not ask for a password: stopping it must be easy.
Everything is owner-only: another user's id/device = 404.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from . import desktop_approvals as store_fn
from . import routes_extension as ext
from .capabilities import flag_allowed, plan_flags
from .errors import ApiProblem

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/satellite")


class DecidePayload(BaseModel):
    decision: str
    password: str = ""


def _owner(request: Request) -> tuple[Any, Any]:
    """Principal + platform, requiring can_satellite and can_desktop (like the dispatch)."""
    principal = ext._principal(request)
    platform = request.app.state.platform
    user = platform.store.get_user(principal.user_id)
    plan = platform.store.get_plan(str((user or {}).get("plan_id") or ""))
    if plan_flags(plan).get("can_satellite") is False:
        raise ApiProblem(403, "satellite not enabled for this plan", code="satellite_not_enabled")
    if not flag_allowed(plan, "can_desktop"):
        raise ApiProblem(403, "desktop control is not enabled for this group", code="desktop_not_enabled")
    return principal, platform


def _view(platform: Any, row: dict[str, Any], *, closed: bool) -> dict[str, Any]:
    device = platform.store.get_device(str(row["user_id"]), str(row["device_id"])) or {}
    try:
        bot = json.loads(row.get("bot_json") or "{}")
    except ValueError:
        bot = {}
    out = {
        "id": row["id"],
        "device_id": row["device_id"],
        "device_name": device.get("alias") or device.get("name") or "",
        "summary": row["summary"],
        "bot": bot,
        "app": row["app"],
        "destructive": bool(row["destructive"]),
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
    }
    if closed:
        out.update(status=row["status"], decided_by=row["decided_by"], decided_at=row["decided_at"])
    return out


@router.get("/approvals")
def list_approvals(request: Request) -> dict[str, Any]:
    principal, platform = _owner(request)
    uid = principal.user_id
    store_fn.expire_stale(platform.store, uid)
    hub = platform.relay_hub
    away = []
    for device_id, state in hub.away_states(uid):
        device = platform.store.get_device(uid, device_id) or {}
        away.append(
            {
                "device_id": device_id,
                "name": device.get("alias") or device.get("name") or "",
                "until": state.get("until"),
                "apps": state.get("apps", []),
            }
        )
    return {
        "away": away,
        "pending": [_view(platform, r, closed=False) for r in store_fn.list_pending(platform.store, uid)],
        "recent": [_view(platform, r, closed=True) for r in store_fn.list_recent(platform.store, uid)],
    }


@router.post("/approvals/{approval_id}/decide")
async def decide_approval(approval_id: str, payload: DecidePayload, request: Request) -> dict[str, Any]:
    principal, platform = _owner(request)
    uid = principal.user_id
    if payload.decision not in ("approve", "deny"):
        raise ApiProblem(400, "decision must be approve or deny", code="invalid_decision")
    st = platform.store
    row = store_fn.get(st, uid, approval_id)
    if row is None:  # nonexistent and another user's are indistinguishable
        raise ApiProblem(404, "approval not found", code="approval_not_found")
    store_fn.expire_stale(st, uid)
    row = store_fn.get(st, uid, approval_id) or row
    if row["status"] == "expired":
        raise ApiProblem(410, "approval expired", code="approval_expired")
    if row["status"] != "pending":
        raise ApiProblem(409, "approval already decided", code="already_decided")
    hub = platform.relay_hub
    device_id = str(row["device_id"])
    if not hub.is_connected(device_id):
        raise ApiProblem(409, "device offline", code="device_offline")
    approve = payload.decision == "approve"
    if approve:
        # password ALWAYS; error and attempt limit are the login's (does not leak which part failed)
        platform.auth.reauthenticate(uid, payload.password)
    user = st.get_user(uid) or {}
    decided_by = str(user.get("email") or user.get("name") or uid)
    status = "remote_approved" if approve else "remote_denied"
    if not store_fn.decide(st, uid, approval_id, status, decided_by):
        # lost the race (another decision, or it won just now): no frame goes out
        again = store_fn.get(st, uid, approval_id) or row
        if again["status"] == "expired" or (again["status"] == "pending"):
            store_fn.expire_stale(st, uid)
            raise ApiProblem(410, "approval expired", code="approval_expired")
        raise ApiProblem(409, "approval already decided", code="already_decided")
    log.info(
        "desktop approval %s: user=%s device=%s approval=%s",
        payload.decision, uid, device_id, approval_id,
    )
    await hub.send_to_device(
        device_id,
        "confirm_decision",
        id=approval_id,
        decision=payload.decision if approve else "deny",
        decided_by=decided_by,
    )
    return _view(platform, store_fn.get(st, uid, approval_id) or row, closed=True)


@router.post("/{device_id}/desktop-halt")
async def desktop_halt(device_id: str, request: Request) -> dict[str, Any]:
    principal, platform = _owner(request)
    if platform.store.get_device(principal.user_id, device_id) is None:
        raise ApiProblem(404, "device not found", code="device_not_found")
    hub = platform.relay_hub
    if not hub.is_connected(device_id):
        raise ApiProblem(409, "device offline", code="device_offline")
    log.info("desktop halt: user=%s device=%s", principal.user_id, device_id)
    await hub.send_to_device(device_id, "desktop_halt", reason="remote_halt")
    return {"ok": True}
