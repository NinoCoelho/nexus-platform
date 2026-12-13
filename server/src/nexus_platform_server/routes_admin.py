"""/admin — backoffice (master only): convites, planos, usuários, sessões,
devices, uso, reset de quota e status de workers."""

from __future__ import annotations

import json
import uuid
from typing import Any

import datetime as _dt
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import Principal
from .security import gen_token, sha256_hex

router = APIRouter(prefix="/admin", dependencies=[])


def _master(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise HTTPException(status_code=401, detail="unauthorized")
    if principal.role != "master":
        raise HTTPException(status_code=403, detail="master only")
    return principal


class PlanPayload(BaseModel):
    name: str
    quota_monthly_usd: float | None = None  # None = ilimitado
    gate_weekly_pct: float = Field(default=25, gt=0, le=100)
    resets_per_month: int = Field(default=0, ge=0)
    reset_release_pct: float = Field(default=20, gt=0, le=100)
    reset_source: str = Field(default="pool", pattern="^(pool|extra)$")
    flags: dict[str, Any] | None = None  # can_satellite, can_create_skills…


class InvitePayload(BaseModel):
    email: str
    plan_id: str | None = None
    ttl_hours: int = Field(default=168, gt=0, le=24 * 30)


@router.post("/plans")
def create_plan(payload: PlanPayload, request: Request) -> dict[str, Any]:
    _master(request)
    store = request.app.state.platform.store
    plan_id = f"plan-{uuid.uuid4().hex[:10]}"
    store.create_plan(
        plan_id=plan_id,
        name=payload.name,
        quota_monthly_usd=payload.quota_monthly_usd,
        gate_weekly_pct=payload.gate_weekly_pct,
        resets_per_month=payload.resets_per_month,
        reset_release_pct=payload.reset_release_pct,
        reset_source=payload.reset_source,
        flags_json=json.dumps(payload.flags or {}, ensure_ascii=False),
    )
    plan = store.get_plan(plan_id)
    assert plan is not None
    return plan


@router.get("/plans")
def list_plans(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return request.app.state.platform.store.list_plans()


@router.post("/invites")
def create_invite(payload: InvitePayload, request: Request) -> dict[str, Any]:
    principal = _master(request)
    store = request.app.state.platform.store
    if payload.plan_id and not store.get_plan(payload.plan_id):
        raise HTTPException(status_code=404, detail="plan not found")
    token = gen_token(24)
    expires_at = (
        _dt.datetime.now(_dt.UTC) + _dt.timedelta(hours=payload.ttl_hours)
    ).isoformat()
    store.create_invite(token, payload.email, payload.plan_id, expires_at, principal.user_id)
    base = str(request.base_url)
    return {
        "token": token,
        "email": payload.email,
        "expires_at": expires_at,
        "link": f"{base}accept?token={token}",
    }


@router.get("/invites")
def list_invites(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return request.app.state.platform.store.list_invites()


@router.get("/users")
def list_users(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return [
        {k: u[k] for k in ("id", "email", "role", "status", "plan_id", "created_at")}
        for u in request.app.state.platform.store.list_users()
    ]


@router.get("/sessions")
def list_sessions(request: Request, user_id: str | None = None) -> list[dict[str, Any]]:
    _master(request)
    return request.app.state.platform.store.list_sessions(user_id)


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    ok = request.app.state.platform.store.revoke_session(session_id)
    return {"revoked": ok}


class DevicePayload(BaseModel):
    name: str
    kind: str = Field(default="satellite", pattern="^(satellite|extension|infra)$")


class CredentialPayload(BaseModel):
    domain: str
    username: str
    password: str
    scope: str = Field(default="user", pattern="^(user|org)$")


@router.get("/devices")
def list_devices(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return request.app.state.platform.store.list_devices()


@router.put("/credentials")
def put_credential(payload: CredentialPayload, request: Request) -> dict[str, Any]:
    """Escopo user (do master) ou org — resolvedo server-side no redeem
    (§7: credenciais org nunca vazam pro cliente fora do ticket)."""
    principal = _master(request)
    platform = request.app.state.platform
    from .security import fernet_for

    f = fernet_for(platform.auth._secret)
    owner = "__org__" if payload.scope == "org" else principal.user_id
    platform.store.upsert_site_credential(
        cred_id=f"cred-{uuid.uuid4().hex[:10]}",
        user_id=owner,
        domain=payload.domain.strip().lower(),
        username=payload.username,
        password_enc=f.encrypt(payload.password.encode("utf-8")).decode("utf-8"),
    )
    return {
        "domain": payload.domain.strip().lower(),
        "username": payload.username,
        "scope": payload.scope,
    }


@router.get("/credentials")
def list_credentials(request: Request) -> list[dict[str, Any]]:
    principal = _master(request)
    rows = request.app.state.platform.store.list_site_credentials(principal.user_id)
    org = request.app.state.platform.store.list_site_credentials("__org__")
    return rows + [{**r, "scope": "org"} for r in org]


class OrgSkillPayload(BaseModel):
    name: str = Field(pattern="^[a-z0-9][a-z0-9-]*$")
    description: str = ""
    content: str = ""


ORG_SKILL_TEMPLATE = """---
name: {name}
description: {description}
---

{content}
"""


@router.post("/skills/org")
def promote_org_skill(payload: OrgSkillPayload, request: Request) -> dict[str, Any]:
    """Promove uma skill para org (§7): cria/atualiza no diretório org do
    gateway; usuários recebem via grant + sync no spawn do worker."""
    _master(request)
    platform = request.app.state.platform
    org_dir = platform.config.data_dir / "org-skills" / payload.name
    org_dir.mkdir(parents=True, exist_ok=True)  # promote §7
    content = payload.content or f"# {payload.name}\n\n{payload.description}\n"
    (org_dir / "SKILL.md").write_text(
        ORG_SKILL_TEMPLATE.format(
            name=payload.name, description=payload.description, content=content
        ),
        encoding="utf-8",
    )
    return {"name": payload.name, "path": str(org_dir)}


@router.get("/skills/org")
def list_org_skills(request: Request) -> list[dict[str, Any]]:
    _master(request)
    platform = request.app.state.platform
    org_dir = platform.config.data_dir / "org-skills"
    if not org_dir.exists():
        return []
    out = []
    for d in sorted(org_dir.iterdir()):
        if not d.is_dir():
            continue
        skill_md = d / "SKILL.md"
        desc = ""
        if skill_md.exists():
            for line in skill_md.read_text(encoding="utf-8").splitlines():  # noqa: E501
                if line.startswith("description:"):
                    desc = line[len("description:"):].strip()
                    break
        out.append({"name": d.name, "description": desc})
    return out


@router.delete("/skills/org/{name}")
def demote_org_skill(name: str, request: Request) -> dict[str, Any]:
    _master(request)
    import shutil

    platform = request.app.state.platform
    org_dir = platform.config.data_dir / "org-skills" / name
    if org_dir.exists():
        shutil.rmtree(org_dir)
    return {"removed": name}


@router.post("/skills/org/{name}/grant/{user_id}")
def grant_org_skill(name: str, user_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    request.app.state.platform.store.grant_skill(user_id, name)
    return {"granted": name, "user_id": user_id}


@router.delete("/skills/org/{name}/grant/{user_id}")
def revoke_org_skill(name: str, user_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    request.app.state.platform.store.revoke_skill(user_id, name)
    return {"revoked": name, "user_id": user_id}


@router.post("/devices")
def create_device(payload: DevicePayload, request: Request) -> dict[str, Any]:
    """Mint de device token — o valor aparece UMA VEZ (hash no DB)."""
    principal = _master(request)
    store = request.app.state.platform.store
    device_id = f"dev-{uuid.uuid4().hex[:10]}"
    token = gen_token(24)
    store.create_device(
        device_id=device_id,
        user_id=principal.user_id,
        name=payload.name,
        kind=payload.kind,
        token_hash=sha256_hex(token),
    )
    return {
        "device_id": device_id,
        "name": payload.name,
        "kind": payload.kind,
        "token": token,
        "note": "guarde agora — o token não é exibido novamente",
    }


@router.delete("/devices/{device_id}")
def revoke_device(device_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    ok = request.app.state.platform.store.revoke_device(device_id)
    return {"revoked": ok}


@router.get("/usage")
def usage(request: Request, user_id: str | None = None) -> dict[str, Any]:
    _master(request)
    return request.app.state.platform.store.usage_summary(user_id)


@router.post("/users/{user_id}/quota-reset")
def admin_quota_reset(user_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    from .quota import QuotaResetDenied

    platform = request.app.state.platform
    try:
        return platform.quota.reset(user_id, actor="admin")
    except QuotaResetDenied as exc:
        raise HTTPException(status_code=409, detail=exc.reason)


@router.get("/workers")
def workers(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return request.app.state.platform.supervisor.status()  # type: ignore[return-value]
