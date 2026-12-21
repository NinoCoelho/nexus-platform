# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Minimal directory (groups/users) for the dashboards Publish dialog.

Native gateway routes (the worker cannot see the users/plans SQLite). Requires a session
and ``can_dashboards`` on the requester's plan (or master). Returns only what is needed:
groups ``{id, name}``; ACTIVE users ``{id, display_name, email}``. Always with a limit.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Any

from fastapi import APIRouter, Request

from .auth import Principal, require_principal
from .capabilities import flag_allowed
from .errors import ApiProblem

router = APIRouter()

_DEFAULT_LIMIT = 50
_MAX_LIMIT = 200
_MIN_USER_Q = 2
_MIN_USER_Q_NON_MASTER = 3
_MAX_Q = 100
_RATE_MAX = 60
_RATE_WINDOW = 60.0
_hits: dict[str, deque[float]] = {}


def _rate_limit(user_id: str) -> None:
    now = time.monotonic()
    hits = _hits.setdefault(user_id, deque())
    while hits and now - hits[0] > _RATE_WINDOW:
        hits.popleft()
    if len(hits) >= _RATE_MAX:
        raise ApiProblem(429, "too many requests", code="rate_limited")
    hits.append(now)


def _guard(request: Request, *, needs_dashboards: bool = True) -> Any:
    platform = request.app.state.platform
    principal: Principal = require_principal(platform.auth, request)
    if principal.role != "master":
        user = platform.store.get_user(principal.user_id)
        if not user or user["status"] != "active":
            raise ApiProblem(403, "user inactive", code="forbidden")
        plan = platform.store.get_plan(str(user.get("plan_id") or ""))
        if needs_dashboards and not flag_allowed(plan, "can_dashboards"):
            raise ApiProblem(
                403, "dashboards are not enabled for your group — ask your admin",
                code="feature_disabled", params={"feature": "can_dashboards"},
            )
    _rate_limit(principal.user_id)
    return platform


def _limit(raw: int | None) -> int:
    if raw is None:
        return _DEFAULT_LIMIT
    return max(1, min(int(raw), _MAX_LIMIT))


@router.get("/directory/groups")
def directory_groups(request: Request, q: str = "", limit: int | None = None) -> dict[str, Any]:
    return _groups(_guard(request), q, limit)


@router.get("/directory/collab/groups")
def directory_collab_groups(request: Request, q: str = "", limit: int | None = None) -> dict[str, Any]:
    """Same list for the Collaboration screens, which every active user has (no dashboards flag)."""
    return _groups(_guard(request, needs_dashboards=False), q, limit)


def _groups(platform: Any, q: str, limit: int | None) -> dict[str, Any]:
    needle = q.strip().lower()[:_MAX_Q]
    rows = [
        {"id": str(p["id"]), "name": str(p["name"])}
        for p in platform.store.list_plans()
        if not needle or needle in str(p["name"]).lower()
    ]
    rows.sort(key=lambda r: (r["name"].lower(), r["id"]))
    return {"groups": rows[: _limit(limit)]}


@router.get("/directory/users")
def directory_users(request: Request, q: str = "", limit: int | None = None) -> dict[str, Any]:
    return _users(_guard(request), request, q, limit)


@router.get("/directory/collab/users")
def directory_collab_users(request: Request, q: str = "", limit: int | None = None) -> dict[str, Any]:
    """Same search for the Collaboration screens (same length limits, same rate limit)."""
    return _users(_guard(request, needs_dashboards=False), request, q, limit)


def _users(platform: Any, request: Request, q: str, limit: int | None) -> dict[str, Any]:
    needle = q.strip().lower()[:_MAX_Q]
    if len(needle) < _MIN_USER_Q:
        raise ApiProblem(
            422, f"q must have at least {_MIN_USER_Q} characters", code="query_too_short"
        )
    # 2-char queries stay valid for the master; for everyone else they return nothing (same
    # response shape, no 422 for the picker) so short prefixes cannot enumerate e-mails.
    if len(needle) < _MIN_USER_Q_NON_MASTER and (
        require_principal(platform.auth, request).role != "master"
    ):
        return {"users": []}
    rows = [
        {"id": str(u["id"]), "display_name": str(u["email"]).split("@")[0], "email": str(u["email"])}
        for u in platform.store.list_users()
        if u["status"] == "active" and needle in str(u["email"]).lower()
    ]
    rows.sort(key=lambda r: (r["email"].lower(), r["id"]))
    return {"users": rows[: _limit(limit)]}
