# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/groups — "Planos" viraram Grupos configuráveis.

Mesmo registro `plans` (plan_id é a chave em users/invites/grants — sem
migração de dados): grupo = plano com vocabulário novo e um extra — skills
por grupo (group_skills: enabled=1 concede além do seed, enabled=0 nega).
A quota é EXCLUSIVAMENTE do grupo; a associação usuário→grupo é feita por
PUT /admin/users/{user_id} (associação mora no diálogo da entidade na UI).
O gate de modelo por grupo vive em flags_json {"models": [...]}.

Compat: /admin/plans (routes_admin) delega para ESTAS funções — uma
implementação só, duas URLs.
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
    flags: dict[str, Any] | None = None  # {"models": [...]} restringe o catálogo LLM


class GroupPatch(BaseModel):
    """PATCH parcial — campo ausente permanece como está."""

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
    """Associação usuário→grupo — a única forma de teto/skills do usuário."""

    group_id: str


def _store(request: Request):
    return request.app.state.platform.store


def user_row(store: Any, user: dict[str, Any]) -> dict[str, Any]:
    """Forma pública de um usuário nas superfícies do admin — grupo
    resolvido (id + nome); sem knobs individuais de quota/skills."""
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


# --- implementação compartilhada (compat /admin/plans aponta aqui) ----------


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
    """Permissões do grupo valem ao vivo: reescreve o estado dos workers dos membros."""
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
    """Toggles vigentes do grupo ({skill: enabled}) — ausência = segue o seed/grants."""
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
def put_user_group(
    user_id: str, payload: UserGroupPayload, request: Request
) -> dict[str, Any]:
    """Move o usuário para o grupo indicado — o teto do grupo novo vale
    imediatamente para baixo (store.set_user_group clampa o allowance do
    período corrente sem migrar consumo)."""
    _master(request)
    store = _store(request)
    if not store.set_user_group(user_id, payload.group_id):
        # desambigua o 404: usuário ou grupo inexistente
        if store.get_user(user_id) is None:
            raise ApiProblem(404, "user not found", code="user_not_found")
        raise ApiProblem(404, "group not found", code="group_not_found")
    updated = store.get_user(user_id)
    assert updated is not None
    return user_row(store, updated)


@router.get("/users/{user_id}/quota")
def get_user_quota(user_id: str, request: Request) -> dict[str, Any]:
    """Snapshot de quota do usuário (UI: 'quota restante' no diálogo)."""
    _master(request)
    platform = request.app.state.platform
    user = platform.store.get_user(user_id)
    if user is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    plan = platform.store.get_plan(user["plan_id"])
    return platform.quota.snapshot(user_id, plan)
