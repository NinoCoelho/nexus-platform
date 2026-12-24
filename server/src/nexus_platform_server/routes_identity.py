# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/identity — Entra ID (OIDC), group map, SharePoint, roles.

Master only. The app secret (OIDC and SharePoint) is write-only: enters via PUT,
is stored as an encrypted ORG credential and NEVER comes back in a response (§7.1).
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import uuid
from typing import Any
from urllib.parse import quote, unquote, urlparse

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .auth import Principal
from .enterprise import ORG_OWNER
from .enterprise_config import OidcConfig, SharepointConfig
from .errors import ApiProblem
from .graph import GraphClient, GraphError
from .oidc import OidcError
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
    site_libraries: dict[str, list[str]] | None = None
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


def _suggested_redirect(request: Request) -> str:
    """Redirect URI with the host the admin actually uses (Origin/Referer),
    not the one the gateway sees behind a proxy or the dev server."""
    origin = request.headers.get("origin", "")
    if not origin:
        ref = request.headers.get("referer", "")
        m = re.match(r"^(https?://[^/]+)", ref)
        origin = m.group(1) if m else ""
    base = origin or str(request.base_url)
    return f"{base.rstrip('/')}/auth/oidc/callback"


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
        "redirect_uri_suggested": _suggested_redirect(request),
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
        "site_libraries": {s: list(ids) for s, ids in cfg.site_libraries},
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
    for site in payload.sites or ():
        _site_ref(site.strip())
    credential = payload.client_secret_credential or ent.sp_config().client_secret_credential
    shared = {ent.oidc_config().client_secret_credential, ent.m365_config().client_secret_credential}
    if payload.client_secret and credential in shared:
        # writing it would overwrite the login / Microsoft 365 app secret
        raise ApiProblem(409, "this secret belongs to another app setup", code="sharepoint_shared_secret")
    _apply(request, "sharepoint", payload, SharepointConfig, ent.sp_config())
    if not {"sites", "libraries", "site_libraries"}.isdisjoint(payload.model_fields_set):
        ent.sharepoint.prune(drop_rows=not ent.estore.get_sync("sharepoint")["running"])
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
        except Exception:  # the status (error) was already recorded by run()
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
    ent.estore.set_role_managed(user_id, False)  # a manual decision beats the group map
    return {"id": user_id, "role": payload.role}


@router.post("/users/{user_id}/status")
def put_user_status(user_id: str, payload: StatusPayload, request: Request) -> dict[str, Any]:
    principal = _master(request)
    platform = request.app.state.platform
    user = platform.store.get_user(user_id)
    if user is None:
        raise ApiProblem(404, "user not found", code="user_not_found")
    if user["status"] == "offboarded":
        # one-way: leaving `offboarded` is not offered (only deletion is) — see offboarding.py
        raise ApiProblem(409, "account is offboarded", code="account_offboarded")
    if user_id == principal.user_id and payload.status != "active":
        raise ApiProblem(409, "cannot deactivate yourself", code="cannot_deactivate_self")
    platform.enterprise.estore.set_user_status(user_id, payload.status)
    revoked = platform.store.revoke_all_sessions(user_id) if payload.status != "active" else 0
    return {"id": user_id, "status": payload.status, "revoked": revoked}


# --- wizard checkpoints ---------------------------------------------------

_GUID = re.compile(r"^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
_DOMAIN = re.compile(r"^([a-z0-9-]+\.)+[a-z]{2,}$", re.IGNORECASE)
# Only the AADSTS code leaves the IdP body (the text may echo details).
_AADSTS = {
    "7000215": "bad_secret",  # invalid secret (copied the Secret ID instead of the Value?)
    "7000222": "expired_secret",
    "700016": "unknown_client",  # client_id does not exist in this tenant
    "90002": "unknown_tenant",
}


def _check(cid: str, status: str, hint: str = "", detail: str = "") -> dict[str, str]:
    return {"id": cid, "status": status, "hint": hint, "detail": detail}


async def _check_secret(
    ent: Any, cfg: Any, http: Any, login_host: str
) -> dict[str, str]:
    secret = ent.credential_value(cfg.client_secret_credential)
    if not secret:
        return _check("secret", "skip", "no_secret")
    try:
        resp = await http.post(
            f"{login_host}/{cfg.tenant}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials", "client_id": cfg.client_id,
                "client_secret": secret, "scope": "https://graph.microsoft.com/.default",
            },
        )
    except Exception as exc:
        return _check("secret", "fail", "idp_unreachable", type(exc).__name__)
    if resp.status_code == 200:
        return _check("secret", "ok")
    try:
        text = str(resp.json().get("error_description", ""))
    except Exception:
        text = ""
    m = re.search(r"AADSTS(\d+)", text)
    code = m.group(1) if m else ""
    return _check("secret", "fail", _AADSTS.get(code, "token_rejected"), f"HTTP {resp.status_code}" + (f" AADSTS{code}" if code else ""))


def _token_roles(token: str) -> set[str] | None:
    """App roles in the (unverified, our own) app-only token: the exact answer to "did the
    admin consent?". ``None`` if the token is not a readable JWT (then we only probe)."""
    try:
        seg = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)))
        return {str(r) for r in data.get("roles") or []}
    except Exception:
        return None


# Any of these application roles lets the sync read users / group memberships.
_NEED = (
    ("User.Read.All", {"User.Read.All", "Directory.Read.All"}),
    ("GroupMember.Read.All", {"GroupMember.Read.All", "Group.Read.All", "Directory.Read.All"}),
)


async def _check_graph(ent: Any, http: Any) -> dict[str, str]:
    graph: GraphClient | None = ent.directory_graph(http)
    if graph is None:
        return _check("graph", "skip", "no_secret")
    try:
        roles = _token_roles(await graph._ensure_token())
        if roles is not None:
            gone = [name for name, ok in _NEED if not (roles & ok)]
            if gone:
                return _check("graph", "warn", "missing_consent", ", ".join(gone))
        missing: list[str] = []
        for path, (perm, _ok) in (("/users?$top=1", _NEED[0]), ("/groups?$top=1", _NEED[1])):
            resp = await graph.request("GET", path)
            if resp.status_code in (401, 403):
                missing.append(perm)
            elif resp.status_code != 200:
                return _check("graph", "warn", "graph_error", f"HTTP {resp.status_code}")
    except GraphError as exc:
        return _check("graph", "skip", "secret_failed", str(exc))
    if missing:
        if roles is not None:  # consent IS in the token, but Graph still refuses
            return _check("graph", "warn", "graph_error", "HTTP 403 " + ", ".join(missing))
        return _check("graph", "warn", "missing_consent", ", ".join(missing))
    return _check("graph", "ok")


@router.post("/identity/oidc/check")
async def check_oidc(request: Request) -> dict[str, Any]:
    """Onboarding wizard checks. Each one is isolated; none
    returns a secret, token or IdP body (only codes and hints)."""
    _master(request)
    ent = _ent(request)
    cfg = ent.oidc_config()
    checks: list[dict[str, str]] = []

    # 1. config
    if not cfg.tenant or cfg.tenant.lower() in ("common", "organizations", "consumers"):
        checks.append(_check("config", "fail", "tenant_invalid"))
    elif not (_GUID.match(cfg.tenant) or _DOMAIN.match(cfg.tenant)):
        checks.append(_check("config", "fail", "tenant_format"))
    elif not cfg.client_id:
        checks.append(_check("config", "fail", "client_missing"))
    elif not ent.secret_configured(cfg.client_secret_credential):
        checks.append(_check("config", "fail", "no_secret"))
    elif not _GUID.match(cfg.client_id):
        checks.append(_check("config", "warn", "client_not_guid"))
    else:
        checks.append(_check("config", "ok"))
    config_ok = checks[0]["status"] in ("ok", "warn")

    # 2. tenant
    if not config_ok:
        checks.append(_check("tenant", "skip", "config_first"))
    else:
        try:
            await ent.oidc._metadata(cfg)
            checks.append(_check("tenant", "ok"))
        except OidcError as exc:
            checks.append(_check("tenant", "fail", "tenant_unreachable", exc.code))

    # 3-4. segredo e Graph
    if checks[1]["status"] != "ok":
        checks.append(_check("secret", "skip", "tenant_first"))
        checks.append(_check("graph", "skip", "tenant_first"))
    else:
        async with ent.http_factory() as http:
            login_host = (
                cfg.authority.split(f"/{cfg.tenant}")[0] if cfg.authority
                else "https://login.microsoftonline.com"
            )
            sec = await _check_secret(ent, cfg, http, login_host)
            checks.append(sec)
            if sec["status"] == "ok":
                checks.append(await _check_graph(ent, http))
            else:
                checks.append(_check("graph", "skip", "secret_first"))

    # 5. redirect
    effective = ent.oidc.redirect_uri(cfg, str(request.base_url))
    suggested = _suggested_redirect(request)
    local = re.match(r"^http://(localhost|127\.0\.0\.1)(:\d+)?/", effective)
    if effective.startswith("http://") and not local:
        checks.append(_check("redirect", "fail", "redirect_http", effective))
    elif effective != suggested:
        checks.append(_check("redirect", "warn", "redirect_differs", effective))
    else:
        checks.append(_check("redirect", "ok", detail=effective))

    ok = all(c["status"] in ("ok", "warn", "skip") for c in checks) and not any(
        c["status"] == "skip" for c in checks if c["id"] != "graph"
    )
    return {"checks": checks, "can_enable": ok, "redirect_uri": effective}


# --- SharePoint: site discovery and setup checks ---------------------------------

_SITE_LIMIT = 500
_SITE_REF = re.compile(r"^[A-Za-z0-9.-]+(:/[^?#\\]+)?$")


def _site_ref(site: str) -> str:
    """``host`` or ``host:/sites/x``. The value goes into a Graph path: nothing that
    could change which resource is read."""
    decoded = unquote(site)
    if (not _SITE_REF.match(site) or "?" in decoded or "#" in decoded or "\\" in decoded
            or any(part in (".", "..") for part in decoded.split("/"))):
        raise ApiProblem(422, "invalid site", code="sharepoint_site_invalid", params={"site": site})
    return site


def _sp_graph(ent: Any, http: Any) -> GraphClient:
    graph = ent.sharepoint_graph(http)
    if graph is None:
        raise ApiProblem(409, "SharePoint not configured", code="sharepoint_not_configured")
    return graph


def _graph_problem(exc: GraphError) -> ApiProblem:
    # never 401/403 here: the web app would read it as our own session failing
    if exc.status in (401, 403):
        return ApiProblem(409, "Graph refused the request", code="sharepoint_listing_denied")
    return ApiProblem(
        502, f"Graph error: {exc}", code="sharepoint_graph_error", params={"reason": str(exc)}
    )


def _site_entry(info: dict[str, Any]) -> dict[str, str] | None:
    """Team/communication sites only: personal (OneDrive) sites are left out."""
    url = urlparse(str(info.get("webUrl") or ""))
    path = url.path.strip("/")
    if (not url.netloc or info.get("isPersonalSite") or path.startswith("personal/")
            or "-my.sharepoint." in url.netloc):
        return None
    return {
        "site": f"{url.netloc}:/{path}" if path else url.netloc,
        "name": str(info.get("displayName") or info.get("name") or path or url.netloc),
        "url": str(info.get("webUrl")),
    }


@router.get("/sharepoint/sites")
async def list_sharepoint_sites(request: Request, q: str = "") -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    q = q.strip()[:100]
    found: dict[str, dict[str, str]] = {}
    truncated = False
    async with ent.http_factory() as http:
        graph = _sp_graph(ent, http)
        url = f"/sites?search={quote(q)}" if q else "/sites/getAllSites"
        try:
            async for page in graph.pages(url):
                for info in page.get("value", []):
                    entry = _site_entry(info)
                    if entry:
                        found[entry["site"]] = entry
                if len(found) >= _SITE_LIMIT:
                    truncated = len(found) > _SITE_LIMIT or bool(page.get("@odata.nextLink"))
                    break
        except GraphError as exc:
            raise _graph_problem(exc) from exc
    sites = sorted(found.values(), key=lambda s: s["name"].lower())
    return {"sites": sites[:_SITE_LIMIT], "truncated": truncated}


@router.get("/sharepoint/libraries")
async def list_sharepoint_libraries(request: Request, site: str) -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    site = _site_ref(site.strip())
    libraries: list[dict[str, str]] = []
    async with ent.http_factory() as http:
        graph = _sp_graph(ent, http)
        try:
            info = await graph.get_json(f"/sites/{site}")
            async for page in graph.pages(f"/sites/{info.get('id')}/drives"):
                libraries += [
                    {"id": str(d["id"]), "name": str(d.get("name", ""))}
                    for d in page.get("value", [])
                    if d.get("driveType") in (None, "documentLibrary")
                ]
        except GraphError as exc:
            raise _graph_problem(exc) from exc
    return {"libraries": libraries}


# role -> application roles that also satisfy it
_SP_NEED = (
    ("Sites.Read.All", {"Sites.Read.All", "Sites.ReadWrite.All", "Sites.FullControl.All"}),
    ("Files.Read.All", {"Files.Read.All", "Files.ReadWrite.All"}),
)


async def _check_sp_consent(graph: GraphClient) -> dict[str, str]:
    try:
        roles = _token_roles(await graph._ensure_token())
        if roles is None:  # unreadable token: probe
            resp = await graph.request("GET", "/sites?search=a")
            if resp.status_code in (401, 403):
                return _check("consent", "fail", "missing_consent", "Sites.Read.All")
            if resp.status_code != 200:
                return _check("consent", "warn", "graph_error", f"HTTP {resp.status_code}")
            return _check("consent", "ok")
    except GraphError as exc:
        return _check("consent", "skip", "secret_failed", str(exc))
    if "Sites.Selected" in roles and not roles & _SP_NEED[0][1]:
        return _check("consent", "warn", "sites_selected")
    gone = [name for name, ok in _SP_NEED if not roles & ok]
    if gone:
        return _check("consent", "fail", "missing_consent", ", ".join(gone))
    return _check("consent", "ok")


async def _check_sp_sites(graph: GraphClient, sites: tuple[str, ...]) -> dict[str, str]:
    if not sites:
        return _check("sites", "skip", "no_sites")
    bad: list[str] = []
    for site in sites[:50]:
        try:
            await graph.get_json(f"/sites/{_site_ref(site)}")
        except (ApiProblem, GraphError):
            bad.append(site)
    if bad:
        return _check("sites", "warn", "site_unreachable", ", ".join(bad))
    return _check("sites", "ok")


@router.post("/sharepoint/check")
async def check_sharepoint(request: Request) -> dict[str, Any]:
    """Wizard checks: codes and hints only, never a secret, token or Graph body."""
    _master(request)
    ent = _ent(request)
    cfg = ent.sp_config()
    if not (_GUID.match(cfg.tenant) or _DOMAIN.match(cfg.tenant)):
        config = _check("config", "fail", "tenant_format" if cfg.tenant else "tenant_invalid")
    elif not cfg.client_id:
        config = _check("config", "fail", "client_missing")
    elif not ent.secret_configured(cfg.client_secret_credential):
        config = _check("config", "fail", "no_secret")
    else:
        config = _check("config", "ok")
    checks = [config]
    if config["status"] != "ok":
        checks += [_check(c, "skip", "config_first") for c in ("secret", "consent", "sites")]
    else:
        async with ent.http_factory() as http:
            secret = await _check_secret(ent, cfg, http, cfg.login_host)
            checks.append(secret)
            graph = ent.sharepoint_graph(http)
            if secret["status"] != "ok" or graph is None:
                checks += [_check(c, "skip", "secret_first") for c in ("consent", "sites")]
            else:
                checks.append(await _check_sp_consent(graph))
                checks.append(await _check_sp_sites(graph, cfg.sites))
    status = {c["id"]: c["status"] for c in checks}
    return {
        "checks": checks,
        "can_list": status["consent"] == "ok",
        "can_enable": status["secret"] == "ok" and status["consent"] in ("ok", "warn"),
    }
