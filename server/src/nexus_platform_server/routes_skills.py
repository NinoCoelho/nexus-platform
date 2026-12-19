# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""§14.1 — PER-USER skill overrides: the user decides what they don't want to see.

Visibility = deployment seed ∩ user overrides ∩ org grants. A
switched-off skill disappears from the worker's catalog (it is not `[unavailable]` — that one
stays listed with a reason; a switched-off one does not exist for the agent). The toggle is
persisted in the control plane (SQLite) and applied via two paths: at spawn
(`NEXUS_SKILLS_DISABLE`) and LIVE through capability-state.json (same
mechanism as the capabilities — the worker re-mirrors on the next turn).

API: the user reads/changes their OWN toggles; the master reads/changes those of any
user. The togglable list is the union seed ∪ granted org — toggling a
skill that does not exist in the deployment is a 404 (the agent never sees junk).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from .auth import Principal
from .errors import ApiProblem

user_router = APIRouter(prefix="/api/skills")
admin_router = APIRouter(prefix="/admin/users")


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def _master(request: Request) -> Principal:
    principal = _principal(request)
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


def _togglable(store: Any, config: Any, user_id: str) -> list[str]:
    """Togglable universe in 3 layers: deployment seed ∪ org skills granted
    to this user; then the user's GROUP (user.plan_id) shapes that
    universe — group_skills enabled=1 grants beyond the seed, enabled=0 denies
    (removes); with no rows the universe is exactly seed ∪ grants. The individual
    override switches off on top of that (via _skill_view)."""
    seeded = [s.strip() for s in (config.seed_skills or "").split(",") if s.strip()]
    user_row = store.get_user(user_id) or {}
    eff = getattr(store, "effective_org_skills", None)
    org = eff({**user_row, "id": user_id}) if eff else set(store.granted_skills(user_id))
    universe = set(seeded) | set(org)
    plan_id = user_row.get("plan_id")
    if plan_id:
        for skill, enabled in store.get_group_skills(str(plan_id)).items():
            if enabled:
                universe.add(skill)
            else:
                universe.discard(skill)
    return sorted(universe)


def _skill_view(store: Any, config: Any, user_id: str) -> dict[str, Any]:
    overrides = store.skill_overrides(user_id)
    skills = [
        {"name": name, "enabled": overrides.get(name, True)}
        for name in _togglable(store, config, user_id)
    ]
    return {"user_id": user_id, "skills": skills}


def _apply_toggle(request: Request, user_id: str, name: str, enabled: bool) -> dict[str, Any]:
    store = request.app.state.platform.store
    config = request.app.state.platform.config
    if name not in _togglable(store, config, user_id):
        raise ApiProblem(404, f"no such skill: {name}", code="skill_not_found", params={"name": name})
    store.set_skill_override(user_id, name, enabled)
    # Applies live on the next turn (same mechanism as capability-state.json);
    # a worker that has not come up yet picks up the env at spawn.
    supervisor = getattr(request.app.state.platform, "supervisor", None)
    if supervisor is not None:
        supervisor.refresh_capability_state(user_id)
    return {"user_id": user_id, "skill": name, "enabled": enabled}


class SkillTogglePayload(BaseModel):
    enabled: bool


async def _engine_catalog(request: Request, user_id: str) -> list[dict[str, Any]]:
    """Engine catalog (the worker's GET /skills): description, trust, tags and
    keys. The gateway shadows `GET /api/skills`, so it enriches here instead
    of leaving the engine's route unreachable. Best-effort: worker down →
    empty list and the gateway's view still applies."""
    supervisor = getattr(request.app.state.platform, "supervisor", None)
    if supervisor is None:
        return []
    try:
        handle = await supervisor.ensure(user_id)
        supervisor.touch(handle)
        resp = await handle.client.get("/skills")
        data = resp.json() if resp.status_code == 200 else []
    except Exception:
        return []
    return [e for e in data if isinstance(e, dict) and isinstance(e.get("name"), str)]


def _merge_catalog(view: dict[str, Any], catalog: list[dict[str, Any]], overrides: dict[str, bool]) -> dict[str, Any]:
    """Adds engine metadata to the togglable skills; engine skills outside the
    togglable universe (created by the user) come in with `togglable: false`
    — toggling them is a 404 by design (the agent always sees them)."""
    by_name = {e["name"]: e for e in catalog}
    meta = ("description", "trust", "tags", "requires_keys", "derived_from")
    out: list[dict[str, Any]] = []
    for sk in view["skills"]:
        extra = by_name.pop(sk["name"], {})
        out.append({**sk, "togglable": True, **{k: extra[k] for k in meta if k in extra}})
    for name, extra in sorted(by_name.items()):
        out.append(
            {"name": name, "enabled": overrides.get(name, True), "togglable": False,
             **{k: extra[k] for k in meta if k in extra}}
        )
    return {**view, "skills": out}


@user_router.get("")
async def list_my_skills(request: Request) -> dict[str, Any]:
    principal = _principal(request)
    store = request.app.state.platform.store
    view = _skill_view(store, request.app.state.platform.config, principal.user_id)
    catalog = await _engine_catalog(request, principal.user_id)
    return _merge_catalog(view, catalog, store.skill_overrides(principal.user_id))


# `/{name}/enabled`, not `/{name}`: the gateway takes priority over the proxy, and
# `PUT /api/skills/{name}` is the engine's content edit (shadowing it made it unreachable)
@user_router.put("/{name}/enabled")
def toggle_my_skill(name: str, payload: SkillTogglePayload, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    return _apply_toggle(request, principal.user_id, name, payload.enabled)


@admin_router.get("/{user_id}/skills")
def list_user_skills(user_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    store = request.app.state.platform.store
    if store.get_user(user_id) is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    return _skill_view(store, request.app.state.platform.config, user_id)


@admin_router.put("/{user_id}/skills/{name}")
def toggle_user_skill(
    user_id: str, name: str, payload: SkillTogglePayload, request: Request
) -> dict[str, Any]:
    _master(request)
    store = request.app.state.platform.store
    if store.get_user(user_id) is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    return _apply_toggle(request, user_id, name, payload.enabled)
