# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/groups — "Plans" became configurable Groups.

Same `plans` record (plan_id is the key in users/invites/grants — no
data migration): group = plan with new vocabulary and an extra — skills
per group (group_skills: enabled=1 grants beyond the seed, enabled=0 denies).
Quota is EXCLUSIVELY the group's; the user→group association is done by
PUT /admin/users/{user_id} (the association lives in the entity dialog in the UI).
The per-group model gate lives in flags_json {"models": [...]}.

Compat: /admin/plans (routes_admin) delegates to THESE functions — a single
implementation, two URLs.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .auth import Principal
from .errors import ApiProblem

router = APIRouter(prefix="/admin")


def _master(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


class GroupPayload(BaseModel):
    name: str
    quota_monthly_usd: float | None = None  # None = ilimitado
    gate_weekly_pct: float = Field(default=25, gt=0, le=100)
    resets_per_month: int = Field(default=0, ge=0)
    reset_release_pct: float = Field(default=20, gt=0, le=100)
    reset_source: str = Field(default="pool", pattern="^(pool|extra)$")
    flags: dict[str, Any] | None = None  # {"models": [...]} restricts the LLM catalog


class GroupPatch(BaseModel):
    """Partial PATCH — an absent field stays as it is."""

    name: str | None = None
    quota_monthly_usd: float | None = None
    gate_weekly_pct: float | None = Field(default=None, gt=0, le=100)
    resets_per_month: int | None = Field(default=None, ge=0)
    reset_release_pct: float | None = Field(default=None, gt=0, le=100)
    reset_source: str | None = Field(default=None, pattern="^(pool|extra)$")
    flags: dict[str, Any] | None = None


class GroupSkillPayload(BaseModel):
    enabled: bool


class UserGroupPayload(BaseModel):
    """User→group association — the only form of user ceiling/skills."""

    group_id: str


def _store(request: Request):
    return request.app.state.platform.store


def user_row(store: Any, user: dict[str, Any]) -> dict[str, Any]:
    """Public shape of a user on the admin surfaces — resolved
    group (id + name); no individual quota/skills knobs."""
    group = store.get_plan(user.get("plan_id"))
    return {
        "id": user["id"],
        "email": user["email"],
        "role": user["role"],
        "status": user["status"],
        "group_id": user.get("plan_id"),
        "group_name": group["name"] if group else None,
        "created_at": user["created_at"],
    }


# --- shared implementation (compat /admin/plans points here) ----------


def create_group(payload: GroupPayload, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_plan_by_name(payload.name):
        raise ApiProblem(409, "a group with this name already exists", code="group_exists")
    group_id = f"plan-{uuid.uuid4().hex[:10]}"
    store.create_plan(
        plan_id=group_id,
        name=payload.name,
        quota_monthly_usd=payload.quota_monthly_usd,
        gate_weekly_pct=payload.gate_weekly_pct,
        resets_per_month=payload.resets_per_month,
        reset_release_pct=payload.reset_release_pct,
        reset_source=payload.reset_source,
        flags_json=json.dumps(payload.flags or {}, ensure_ascii=False),
    )
    group = store.get_plan(group_id)
    assert group is not None
    return group


def list_groups(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return _store(request).list_plans()


def patch_group(group_id: str, payload: GroupPatch, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    updated = store.update_plan(
        group_id,
        name=payload.name,
        quota_monthly_usd=payload.quota_monthly_usd,
        gate_weekly_pct=payload.gate_weekly_pct,
        resets_per_month=payload.resets_per_month,
        reset_release_pct=payload.reset_release_pct,
        reset_source=payload.reset_source,
        flags_json=(
            json.dumps(payload.flags, ensure_ascii=False)
            if payload.flags is not None
            else None
        ),
    )
    if updated is None:
        raise ApiProblem(404, "group not found", code="group_not_found")
    if payload.flags is not None:
        refresh_group_workers(request, group_id)
    return updated


def refresh_group_workers(request: Request, group_id: str) -> None:
    """Group permissions apply live: rewrites the state of the members' workers."""
    supervisor = getattr(request.app.state.platform, "supervisor", None)
    if supervisor is None:
        return
    for user in _store(request).list_users():
        if user.get("plan_id") == group_id:
            supervisor.refresh_capability_state(str(user["id"]))


# --- rotas -------------------------------------------------------------------


@router.get("/groups")
def list_groups_route(request: Request) -> list[dict[str, Any]]:
    return list_groups(request)


@router.post("/groups")
def create_group_route(payload: GroupPayload, request: Request) -> dict[str, Any]:
    return create_group(payload, request)


@router.patch("/groups/{group_id}")
def patch_group_route(
    group_id: str, payload: GroupPatch, request: Request
) -> dict[str, Any]:
    return patch_group(group_id, payload, request)


@router.get("/groups/{group_id}/skills")
def get_group_skills(group_id: str, request: Request) -> dict[str, bool]:
    """Current group toggles ({skill: enabled}) — absence = follows the seed/grants."""
    _master(request)
    store = _store(request)
    if store.get_plan(group_id) is None:
        raise ApiProblem(404, "group not found", code="group_not_found")
    return store.get_group_skills(group_id)


@router.put("/groups/{group_id}/skills/{name}")
def put_group_skill(
    group_id: str, name: str, payload: GroupSkillPayload, request: Request
) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_plan(group_id) is None:
        raise ApiProblem(404, "group not found", code="group_not_found")
    store.set_group_skill(group_id, name, payload.enabled)
    return {"group_id": group_id, "skill": name, "enabled": payload.enabled}


@router.delete("/groups/{group_id}/skills/{name}")
def delete_group_skill(group_id: str, name: str, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_plan(group_id) is None:
        raise ApiProblem(404, "group not found", code="group_not_found")
    removed = store.delete_group_skill(group_id, name)
    return {"group_id": group_id, "skill": name, "removed": removed}


@router.put("/users/{user_id}")
async def put_user_group(
    user_id: str, payload: UserGroupPayload, request: Request
) -> dict[str, Any]:
    """Moves the user to the given group — the new group's ceiling applies
    immediately downward (store.set_user_group clamps the allowance of the
    current period without migrating consumption)."""
    _master(request)
    store = _store(request)
    if not store.set_user_group(user_id, payload.group_id):
        # disambiguates the 404: user or group nonexistent
        if store.get_user(user_id) is None:
            raise ApiProblem(404, "user not found", code="user_not_found")
        raise ApiProblem(404, "group not found", code="group_not_found")
    updated = store.get_user(user_id)
    assert updated is not None
    sup = getattr(request.app.state.platform, "supervisor", None)
    resync = getattr(sup, "resync_org_skills", None)
    if resync is not None:  # new group => different org skills visible
        await resync()
    return user_row(store, updated)


@router.get("/users/{user_id}/quota")
def get_user_quota(user_id: str, request: Request) -> dict[str, Any]:
    """User quota snapshot (UI: 'remaining quota' in the dialog)."""
    _master(request)
    platform = request.app.state.platform
    user = platform.store.get_user(user_id)
    if user is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    plan = platform.store.get_plan(user["plan_id"])
    return platform.quota.snapshot(user_id, plan)
