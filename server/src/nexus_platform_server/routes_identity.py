"""/admin/identity — Entra ID (OIDC), mapa de grupos, SharePoint, roles.

Só master. O segredo do app (OIDC e SharePoint) é write-only: entra por PUT,
é gravado como credencial ORG cifrada e NUNCA volta em resposta (§7.1).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .auth import Principal
from .enterprise import ORG_OWNER
from .enterprise_config import OidcConfig, SharepointConfig
from .errors import ApiProblem
from .graph import GraphError
from .security import encrypt_secret

router = APIRouter(prefix="/admin")


def _master(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


def _ent(request: Request):
    return request.app.state.platform.enterprise


class OidcPayload(BaseModel):
    enabled: bool | None = None
    tenant: str | None = Field(default=None, max_length=200)
    client_id: str | None = Field(default=None, max_length=200)
    client_secret_credential: str | None = Field(default=None, max_length=80)
    redirect_uri: str | None = Field(default=None, max_length=400)
    allowed_domains: list[str] | None = None
    auto_provision: bool | None = None
    link_existing: bool | None = None
    link_master: bool | None = None
    label: str | None = Field(default=None, max_length=60)
    sync_minutes: int | None = Field(default=None, ge=0, le=1440)
    client_secret: str | None = Field(default=None, max_length=4000)  # write-only


class SharepointPayload(BaseModel):
    enabled: bool | None = None
    tenant: str | None = Field(default=None, max_length=200)
    client_id: str | None = Field(default=None, max_length=200)
    client_secret_credential: str | None = Field(default=None, max_length=80)
    sites: list[str] | None = None
    libraries: list[str] | None = None
    sync_minutes: int | None = Field(default=None, ge=0, le=10080)
    acl_refresh_minutes: int | None = Field(default=None, ge=1, le=10080)
    acl_max_age_hours: int | None = Field(default=None, ge=0, le=8760)
    max_file_mb: int | None = Field(default=None, ge=1, le=200)
    client_secret: str | None = Field(default=None, max_length=4000)  # write-only


class GroupMapPayload(BaseModel):
    entra_group_id: str = Field(min_length=1, max_length=80)
    label: str = Field(default="", max_length=120)
    plan_id: str | None = None
    grant_role: str = Field(default="", pattern="^(|kb-editor)$")


class RolePayload(BaseModel):
    role: str = Field(pattern="^(user|kb-editor)$")


class StatusPayload(BaseModel):
    status: str = Field(pattern="^(active|disabled)$")


def _save_secret(request: Request, name: str, value: str) -> None:
    platform = request.app.state.platform
    platform.store.upsert_credential(
        cred_id=uuid.uuid4().hex,
        scope="org",
        owner_id=ORG_OWNER,
        name=name,
        value_enc=encrypt_secret(platform.auth._secret, value),
        kind="secret",
    )


def _oidc_view(ent: Any, cfg: OidcConfig, request: Request) -> dict[str, Any]:
    return {
        "enabled": cfg.enabled,
        "ready": cfg.ready,
        "tenant": cfg.tenant,
        "client_id": cfg.client_id,
        "client_secret_credential": cfg.client_secret_credential,
        "secret_configured": ent.secret_configured(cfg.client_secret_credential),
        "redirect_uri": cfg.redirect_uri,
        "redirect_uri_effective": ent.oidc.redirect_uri(cfg, str(request.base_url)),
        "allowed_domains": list(cfg.allowed_domains),
        "auto_provision": cfg.auto_provision,
        "link_existing": cfg.link_existing,
        "link_master": cfg.link_master,
        "label": cfg.label,
        "sync_minutes": cfg.sync_minutes,
    }


def _sp_view(ent: Any, cfg: SharepointConfig) -> dict[str, Any]:
    return {
        "enabled": cfg.enabled,
        "ready": cfg.ready,
        "tenant": cfg.tenant,
        "client_id": cfg.client_id,
        "client_secret_credential": cfg.client_secret_credential,
        "secret_configured": ent.secret_configured(cfg.client_secret_credential),
        "sites": list(cfg.sites),
        "libraries": list(cfg.libraries),
        "sync_minutes": cfg.sync_minutes,
        "acl_refresh_minutes": cfg.acl_refresh_minutes,
        "acl_max_age_hours": cfg.acl_max_age_hours,
        "max_file_mb": cfg.max_file_mb,
    }


@router.get("/identity")
def get_identity(request: Request) -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    return {
        "oidc": _oidc_view(ent, ent.oidc_config(), request),
        "group_map": ent.estore.list_group_map(),
        "sharepoint": _sp_view(ent, ent.sp_config()),
        "status": {**ent.overview(), "drives": ent.estore.list_drives()},
    }


def _apply(request: Request, key: str, payload: BaseModel, cfg_cls: Any, current: Any) -> None:
    ent = _ent(request)
    data = payload.model_dump(exclude_none=True)
    secret = data.pop("client_secret", None)
    overrides = {**ent.estore.get_setting(key), **data}
    ent.estore.set_setting(key, overrides)
    if secret:
        name = data.get("client_secret_credential") or current.client_secret_credential
        _save_secret(request, name, secret)


@router.put("/identity/oidc")
def put_oidc(payload: OidcPayload, request: Request) -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    _apply(request, "oidc", payload, OidcConfig, ent.oidc_config())
    return _oidc_view(ent, ent.oidc_config(), request)


@router.put("/identity/sharepoint")
def put_sharepoint(payload: SharepointPayload, request: Request) -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    _apply(request, "sharepoint", payload, SharepointConfig, ent.sp_config())
    return _sp_view(ent, ent.sp_config())


@router.put("/identity/group-map")
def put_group_map(payload: GroupMapPayload, request: Request) -> list[dict[str, Any]]:
    _master(request)
    ent = _ent(request)
    if payload.plan_id and request.app.state.platform.store.get_plan(payload.plan_id) is None:
        raise ApiProblem(404, "group not found", code="group_not_found")
    ent.estore.put_group_map(
        payload.entra_group_id.strip(), payload.label, payload.plan_id, payload.grant_role
    )
    return ent.estore.list_group_map()


@router.delete("/identity/group-map/{entra_group_id}")
def delete_group_map(entra_group_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    return {"deleted": _ent(request).estore.delete_group_map(entra_group_id)}


@router.post("/identity/directory-sync")
async def run_directory_sync(request: Request) -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    if not ent.oidc_config().ready:
        raise ApiProblem(409, "OIDC not configured", code="oidc_not_configured")
    try:
        return await ent.run_directory_sync()
    except GraphError as exc:
        raise ApiProblem(
            502, f"directory sync failed: {exc}", code="directory_sync_failed",
            params={"reason": str(exc)},
        ) from exc


@router.post("/sharepoint/sync")
async def run_sharepoint_sync(request: Request, wait: bool = False) -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    if not ent.sp_config().ready:
        raise ApiProblem(409, "SharePoint not configured", code="sharepoint_not_configured")
    if ent.estore.get_sync("sharepoint")["running"]:
        return {"started": False, "reason": "already running"}
    if wait:
        try:
            return {"started": True, "stats": await ent.sharepoint.run()}
        except GraphError as exc:
            raise ApiProblem(
                502, f"sharepoint sync failed: {exc}", code="sharepoint_sync_failed",
                params={"reason": str(exc)},
            ) from exc

    async def _bg() -> None:
        try:
            await ent.sharepoint.run()
        except Exception:  # o status (error) já foi gravado por run()
            pass

    asyncio.create_task(_bg())
    return {"started": True}


@router.get("/sharepoint/status")
def sharepoint_status(request: Request) -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    return {
        "sync": ent.estore.get_sync("sharepoint"),
        "drives": ent.estore.list_drives(),
        "docs": ent.index.count("sp"),
    }


@router.put("/users/{user_id}/role")
def put_user_role(user_id: str, payload: RolePayload, request: Request) -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    user = request.app.state.platform.store.get_user(user_id)
    if user is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    if user["role"] == "master":
        raise ApiProblem(409, "the master role cannot be changed here", code="master_role_locked")
    ent.estore.set_user_role(user_id, payload.role)
    ent.estore.set_role_managed(user_id, False)  # decisão manual vence o mapa de grupos
    return {"id": user_id, "role": payload.role}


@router.post("/users/{user_id}/status")
def put_user_status(user_id: str, payload: StatusPayload, request: Request) -> dict[str, Any]:
    principal = _master(request)
    platform = request.app.state.platform
    user = platform.store.get_user(user_id)
    if user is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    if user_id == principal.user_id and payload.status != "active":
        raise ApiProblem(409, "cannot deactivate yourself", code="cannot_deactivate_self")
    platform.enterprise.estore.set_user_status(user_id, payload.status)
    revoked = platform.store.revoke_all_sessions(user_id) if payload.status != "active" else 0
    return {"id": user_id, "status": payload.status, "revoked": revoked}
