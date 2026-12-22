# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skill catalog: user API (/api/catalog) and admin API (/admin/catalog).

Flow: publish (automatic gate) → clone (without credentials) → admin promotes
to corporate (groups + per-key credential decision). See docs/skills-lifecycle.md.
"""

from __future__ import annotations

import json
import shutil
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from platform_core.secrets import env_key

from . import skill_catalog as sc
from .auth import Principal
from .errors import ApiProblem
from .security import fernet_for

user_router = APIRouter(prefix="/api/catalog")
admin_router = APIRouter(prefix="/admin/catalog")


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


def _user(request: Request, principal: Principal) -> dict[str, Any]:
    user = request.app.state.platform.store.get_user(principal.user_id)
    if user is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return user


def _item_view(store: Any, item: dict[str, Any]) -> dict[str, Any]:
    ver = store.catalog_version(item["name"], int(item["latest_version"])) or {}
    return {
        "name": item["name"],
        "description": item["description"],
        "owner_id": item["owner_id"],
        "version": item["latest_version"],
        "tier": item["tier"],
        "status": item["status"],
        "requires_keys": json.loads(ver.get("requires_keys_json") or "[]"),
        "published_at": ver.get("published_at"),
    }


# ---- user ------------------------------------------------------------------


class PublishPayload(BaseModel):
    skill: str


class ClonePayload(BaseModel):
    overwrite: bool = False


@user_router.post("/publish", status_code=201)
def publish_skill(payload: PublishPayload, request: Request) -> dict[str, Any]:
    p = _principal(request)
    platform = request.app.state.platform
    return sc.publish(platform.config, platform.store, _user(request, p), payload.skill)


@user_router.get("")
def list_catalog(request: Request, q: str = "") -> list[dict[str, Any]]:
    _principal(request)
    store = request.app.state.platform.store
    needle = q.strip().lower()
    return [
        _item_view(store, i)
        for i in store.catalog_list()
        if not needle or needle in i["name"].lower() or needle in i["description"].lower()
    ]


@user_router.get("/updates")
def list_updates(request: Request) -> list[dict[str, Any]]:
    p = _principal(request)
    return request.app.state.platform.store.clone_updates(p.user_id)


@user_router.get("/{name}")
def get_catalog_item(name: str, request: Request) -> dict[str, Any]:
    _principal(request)
    store = request.app.state.platform.store
    item = store.catalog_get(name)
    if item is None or item["status"] != "published":
        raise ApiProblem(404, "skill not in catalog", code="catalog_not_found")
    return _item_view(store, item)


@user_router.post("/{name}/clone", status_code=201)
def clone_skill(name: str, request: Request, payload: ClonePayload | None = None) -> dict[str, Any]:
    p = _principal(request)
    platform = request.app.state.platform
    return sc.clone(
        platform.config, platform.store, _user(request, p), name,
        overwrite=bool(payload and payload.overwrite),
    )


@user_router.delete("/{name}", status_code=204)
def withdraw_skill(name: str, request: Request) -> None:
    p = _principal(request)
    store = request.app.state.platform.store
    item = store.catalog_get(name)
    if item is None:
        raise ApiProblem(404, "skill not in catalog", code="catalog_not_found")
    if item["owner_id"] != p.user_id and p.role != "master":
        raise ApiProblem(403, "only the owner or an admin", code="forbidden")
    store.catalog_set(name, status="withdrawn")
    store.catalog_audit(p.user_id, "withdraw", name, int(item["latest_version"]))


# ---- admin -----------------------------------------------------------------


class CredentialDecision(BaseModel):
    key: str
    # promote: goes to the corporate store; user: each one uses their own
    mode: Literal["promote", "user"] = "user"
    # promote: copy the publisher's credential (same name) or a typed value
    source: Literal["publisher", "value"] = "publisher"
    value: str | None = Field(default=None, max_length=8000)


class PromotePayload(BaseModel):
    groups: list[str] = Field(default_factory=list)  # group ids; ["*"] = all
    credentials: list[CredentialDecision] = Field(default_factory=list)


class AccessPayload(BaseModel):
    groups: list[str]


def _promote_credential(
    request: Request, name: str, owner_id: str, d: CredentialDecision, requires: list[str]
) -> str:
    platform = request.app.state.platform
    store = platform.store
    if d.key not in requires:
        raise ApiProblem(422, f"{d.key} is not a requires_keys of the skill", code="credential_unknown")
    f = fernet_for(platform.auth._secret)
    if d.source == "value":
        if not d.value:
            raise ApiProblem(422, f"missing value for {d.key}", code="credential_value_missing")
        value_enc, kind = f.encrypt(d.value.encode()).decode(), "api-key"
    else:
        src = next(
            (
                c
                for c in store.list_credentials("user", owner_id)
                if env_key(str(c["name"])) == d.key
            ),
            None,
        )
        if src is None:
            raise ApiProblem(
                422, f"publisher has no credential {d.key}", code="credential_publisher_missing"
            )
        row = store.get_credential(src["id"])
        value_enc, kind = row["value_enc"], row["kind"]  # encrypted copy; never in clear
    cred_id = store.upsert_credential(
        f"cred-{uuid.uuid4().hex[:10]}", "org", "__org__", d.key, value_enc, kind
    )
    grants = [
        {"subject_type": g["subject_type"], "subject_id": g["subject_id"]}
        for g in store.list_credential_grants(cred_id)
    ]
    if not any(g["subject_type"] == "skill" and g["subject_id"] == name for g in grants):
        grants.append({"subject_type": "skill", "subject_id": name})
    store.set_credential_grants(cred_id, grants)
    return cred_id



async def _resync_org_skills(request: Request) -> None:
    """Live workers must see the change now, not at their next spawn."""
    sup = getattr(request.app.state.platform, "supervisor", None)
    resync = getattr(sup, "resync_org_skills", None)
    if resync is not None:
        await resync()


@admin_router.post("/{name}/promote")
async def promote_skill(name: str, payload: PromotePayload, request: Request) -> dict[str, Any]:
    p = _master(request)
    platform = request.app.state.platform
    store = platform.store
    item = store.catalog_get(name)
    if item is None or item["status"] != "published":
        raise ApiProblem(404, "skill not in catalog", code="catalog_not_found")
    if not payload.groups:
        raise ApiProblem(422, "provide groups or ['*']", code="groups_required")
    version = int(item["latest_version"])
    ver = store.catalog_version(name, version) or {}
    requires = json.loads(ver.get("requires_keys_json") or "[]")

    # validate before any side effect
    decisions = {d.key: d for d in payload.credentials}
    unknown = sorted(set(decisions) - set(requires))
    if unknown:
        raise ApiProblem(422, f"not a requires_keys of the skill: {unknown}", code="credential_unknown")
    promoted: list[str] = []
    for key in requires:
        d = decisions.get(key)
        if d and d.mode == "promote":
            promoted.append(key)
    for key in promoted:
        d = decisions[key]
        if d.source == "value" and not d.value:
            raise ApiProblem(422, f"missing value for {key}", code="credential_value_missing")
        if d.source == "publisher" and not any(
            env_key(str(c["name"])) == key
            for c in store.list_credentials("user", item["owner_id"])
        ):
            raise ApiProblem(
                422, f"publisher has no credential {key}", code="credential_publisher_missing"
            )

    org_dir = platform.config.data_dir / "org-skills" / name
    if org_dir.exists():
        shutil.rmtree(org_dir)
    sc._copy_tree(sc.package_dir(platform.config, name, version), org_dir)
    store.set_org_skill_access(name, payload.groups)
    for key in promoted:
        _promote_credential(request, name, item["owner_id"], decisions[key], requires)
    store.catalog_set(name, tier="org")
    store.catalog_audit(
        p.user_id, "promote", name, version,
        json.dumps({"groups": payload.groups, "credentials_promoted": promoted,
                    "credentials_per_user": [k for k in requires if k not in promoted]}),
    )
    await _resync_org_skills(request)
    return {
        "name": name, "version": version, "groups": payload.groups,
        "credentials_promoted": promoted,
        "credentials_per_user": [k for k in requires if k not in promoted],
    }


@admin_router.put("/{name}/access")
async def set_access(name: str, payload: AccessPayload, request: Request) -> dict[str, Any]:
    p = _master(request)
    store = request.app.state.platform.store
    item = store.catalog_get(name)
    if item is None or item["tier"] != "org":
        raise ApiProblem(404, "skill is not corporate", code="catalog_not_org")
    if not payload.groups:
        raise ApiProblem(422, "provide groups or ['*']", code="groups_required")
    store.set_org_skill_access(name, payload.groups)
    store.catalog_audit(p.user_id, "access", name, detail=json.dumps(payload.groups))
    await _resync_org_skills(request)
    return {"name": name, "groups": payload.groups}


@admin_router.post("/{name}/demote")
async def demote_skill(
    name: str, request: Request, remove_credentials: bool = False
) -> dict[str, Any]:
    p = _master(request)
    platform = request.app.state.platform
    store = platform.store
    item = store.catalog_get(name)
    if item is None or item["tier"] != "org":
        raise ApiProblem(404, "skill is not corporate", code="catalog_not_org")
    shutil.rmtree(platform.config.data_dir / "org-skills" / name, ignore_errors=True)
    store.revoke_skill_everywhere(name)
    removed: list[str] = []
    if remove_credentials:
        for c in store.list_credentials("org", "__org__"):
            grants = store.list_credential_grants(c["id"])
            if grants and all(
                g["subject_type"] == "skill" and g["subject_id"] == name for g in grants
            ):
                store.delete_credential(c["id"])
                removed.append(c["name"])
    store.catalog_set(name, tier="community")
    store.catalog_audit(p.user_id, "demote", name, detail=json.dumps({"credentials_removed": removed}))
    await _resync_org_skills(request)
    return {"name": name, "credentials_removed": removed}


@admin_router.get("")
def admin_list(request: Request) -> list[dict[str, Any]]:
    _master(request)
    store = request.app.state.platform.store
    return [
        {**_item_view(store, i), "groups": store.org_skill_access(i["name"])}
        for i in store.catalog_list(include_withdrawn=True)
    ]
