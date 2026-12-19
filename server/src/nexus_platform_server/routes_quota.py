# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/quota — snapshot and self-service reset for the user (monthly model + weekly
gates + resets, brief §7)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from .auth import Principal
from .errors import ApiProblem
from .quota import QuotaResetDenied

router = APIRouter(prefix="/quota")


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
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
        raise ApiProblem(
            409, f"quota reset denied: {exc.reason}", code=f"quota_reset_{exc.reason}"
        ) from exc
