"""/quota — snapshot e reset self-service do usuário (modelo mensal + gates
semanais + resets, brief §7)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from .auth import Principal
from .quota import QuotaResetDenied

router = APIRouter(prefix="/quota")


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise HTTPException(status_code=401, detail="unauthorized")
    return principal


@router.get("")
def quota_snapshot(request: Request) -> dict[str, Any]:
    platform = request.app.state.platform
    principal = _principal(request)
    user = platform.store.get_user(principal.user_id)
    plan = platform.store.get_plan(user["plan_id"]) if user else None
    return platform.quota.snapshot(principal.user_id, plan)


@router.post("/reset")
def quota_reset(request: Request) -> dict[str, Any]:
    platform = request.app.state.platform
    principal = _principal(request)
    try:
        return platform.quota.reset(principal.user_id, actor="self")
    except QuotaResetDenied as exc:
        raise HTTPException(
            status_code=409,
            detail={"reason": exc.reason, "code": "quota_reset_denied"},
        )
