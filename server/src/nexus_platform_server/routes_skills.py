# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""§14.1 — overrides de skills POR USUÁRIO: o usuário decide o que não quer ver.

Visibilidade = seed do deployment ∩ overrides do usuário ∩ grants org. A
skill desligada some do catálogo do worker (não é `[unavailable]` — aquela
fica listada com motivo; desligada não existe para o agente). O toggle é
persistido no control plane (SQLite) e aplicado por dois caminhos: no spawn
(`NEXUS_SKILLS_DISABLE`) e AO VIVO pelo capability-state.json (mesmo
mecanismo das capabilities — o worker re-espelha no próximo turno).

API: o usuário lê/altera os PRÓPRIOS toggles; master lê/altera os de qualquer
usuário. A lista de togglável é a união seed ∪ org concedidas — toggle de
skill inexistente no deployment é 404 (o agente nunca vê lixo).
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
    """Universo togglável em 3 camadas: seed do deployment ∪ org concedidas
    a este usuário; depois o GRUPO do usuário (user.plan_id) molda esse
    universo — group_skills enabled=1 concede além do seed, enabled=0 nega
    (remove); sem linhas o universo é exatamente seed ∪ grants. O override
    individual desliga em cima disso (via _skill_view)."""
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
    # Vale ao vivo no próximo turno (mesmo mecanismo do capability-state.json);
    # o worker que ainda não subiu pega o env no spawn.
    supervisor = getattr(request.app.state.platform, "supervisor", None)
    if supervisor is not None:
        supervisor.refresh_capability_state(user_id)
    return {"user_id": user_id, "skill": name, "enabled": enabled}


class SkillTogglePayload(BaseModel):
    enabled: bool


async def _engine_catalog(request: Request, user_id: str) -> list[dict[str, Any]]:
    """Catálogo do motor (GET /skills do worker): descrição, trust, tags e
    chaves. O gateway sombreia `GET /api/skills`, então enriquece aqui em vez
    de deixar a rota do motor inalcançável. Best-effort: worker fora do ar →
    lista vazia e a visão do gateway segue valendo."""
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
    """Soma metadados do motor às skills togglaveis; skills do motor fora do
    universo togglável (criadas pelo usuário) entram com `togglable: false`
    — o toggle delas é 404 por desenho (o agente sempre as vê)."""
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


# `/{name}/enabled`, não `/{name}`: o gateway tem prioridade sobre o proxy, e
# `PUT /api/skills/{name}` é a edição de conteúdo do motor (sombreá-la a tornava inalcançável)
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
