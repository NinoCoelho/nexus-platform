# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Service credentials (§7.1) — service API keys/tokens/logins, scopes
``org`` (master) and ``user`` (private), with grants per user/plan/skill.

Values are **write-only by construction** (invariant no. 15): never
returned by the API — not even to the master; listing returns only metadata.
Resolution happens server-side at worker spawn (supervisor injects the
entitled set into the env, memory-only, reference by name).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .auth import Principal
from .errors import ApiProblem
from .security import fernet_for

user_router = APIRouter(prefix="/api/credentials")
admin_router = APIRouter(prefix="/admin/credentials/service")

_VALID_KINDS = {"api-key", "token", "secret", "login"}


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


def _fernet(request: Request):
    platform = request.app.state.platform
    return fernet_for(platform.auth._secret)


def _encrypt(request: Request, value: str) -> str:
    return _fernet(request).encrypt(value.encode("utf-8")).decode("utf-8")


class CredentialPayload(BaseModel):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    value: str = Field(min_length=1, max_length=8000)
    kind: str = "api-key"


class GrantPayload(BaseModel):
    subject_type: str = Field(pattern=r"^(user|plan|skill)$")
    subject_id: str = Field(min_length=1, max_length=120)


class GrantsPayload(BaseModel):
    grants: list[GrantPayload]


def _origin_of(cred: dict[str, Any]) -> str:
    if cred["scope"] == "user":
        return "user"
    return "org"


# ---- user surface -------------------------------------------------


@user_router.get("")
def list_my_credentials(request: Request) -> list[dict[str, Any]]:
    """Metadata of the credentials the user's turn resolves: private +
    org ones granted to them (direct/plan) + org ones granted to skills (§7.1)."""
    platform = request.app.state.platform
    principal = _principal(request)
    user = platform.store.get_user(principal.user_id)
    if user is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    out: list[dict[str, Any]] = []
    for cred in platform.store.resolve_credentials_for_user(user):
        out.append({
            "id": cred["id"],
            "name": cred["name"],
            "kind": cred["kind"],
            "origin": _origin_of(cred),
            "updated_at": cred["updated_at"],
        })
    return out


@user_router.post("", status_code=201)
def create_my_credential(payload: CredentialPayload, request: Request) -> dict[str, Any]:
    """Creates a PRIVATE user credential (for their skills — §7.1)."""
    platform = request.app.state.platform
    principal = _principal(request)
    if payload.kind not in _VALID_KINDS:
        raise ApiProblem(422, "invalid credential kind", code="credential_kind_invalid")
    cred_id = f"cred-{uuid.uuid4().hex[:10]}"
    platform.store.upsert_credential(
        cred_id=cred_id,
        scope="user",
        owner_id=principal.user_id,
        name=payload.name,
        value_enc=_encrypt(request, payload.value),
        kind=payload.kind,
    )
    return {"id": cred_id, "name": payload.name, "origin": "user"}


@user_router.patch("/{cred_id}")
def update_my_credential(cred_id: str, payload: CredentialPayload, request: Request) -> dict[str, Any]:
    """Updates value/kind of an own credential (editing replaces — §7.1)."""
    platform = request.app.state.platform
    principal = _principal(request)
    cred = platform.store.get_credential(cred_id)
    if cred is None or cred["scope"] != "user" or cred["owner_id"] != principal.user_id:
        raise ApiProblem(404, "credential not found", code="credential_not_found")
    platform.store.upsert_credential(
        cred_id=cred_id,
        scope="user",
        owner_id=principal.user_id,
        name=payload.name,
        value_enc=_encrypt(request, payload.value),
        kind=payload.kind if payload.kind in _VALID_KINDS else cred["kind"],
    )
    return {"id": cred_id, "name": payload.name}


@user_router.delete("/{cred_id}", status_code=204)
def delete_my_credential(cred_id: str, request: Request) -> None:
    platform = request.app.state.platform
    principal = _principal(request)
    cred = platform.store.get_credential(cred_id)
    if cred is None or cred["scope"] != "user" or cred["owner_id"] != principal.user_id:
        raise ApiProblem(404, "credential not found", code="credential_not_found")
    platform.store.delete_credential(cred_id)


# ---- master (org) surface --------------------------------------------


@admin_router.get("")
def list_org_credentials(request: Request) -> list[dict[str, Any]]:
    platform = request.app.state.platform
    _master(request)
    out = []
    for cred in platform.store.list_credentials("org", "__org__"):
        out.append({
            **cred,
            "grants": platform.store.list_credential_grants(cred["id"]),
        })
    return out


@admin_router.put("")
def put_org_credential(payload: CredentialPayload, request: Request) -> dict[str, Any]:
    """Creates/updates an org credential (by name). Value replaced, never read."""
    platform = request.app.state.platform
    _master(request)
    if payload.kind not in _VALID_KINDS:
        raise ApiProblem(422, "invalid credential kind", code="credential_kind_invalid")
    cred_id = platform.store.upsert_credential(
        cred_id=f"cred-{uuid.uuid4().hex[:10]}",
        scope="org",
        owner_id="__org__",
        name=payload.name,
        value_enc=_encrypt(request, payload.value),
        kind=payload.kind,
    )
    return {"id": cred_id, "name": payload.name, "scope": "org"}


@admin_router.delete("/{cred_id}", status_code=204)
def delete_org_credential(cred_id: str, request: Request) -> None:
    platform = request.app.state.platform
    _master(request)
    cred = platform.store.get_credential(cred_id)
    if cred is None or cred["scope"] != "org":
        raise ApiProblem(404, "credential not found", code="credential_not_found")
    platform.store.delete_credential(cred_id)


@admin_router.put("/{cred_id}/grants")
def set_org_grants(cred_id: str, payload: GrantsPayload, request: Request) -> dict[str, Any]:
    """Grants of the org credential: users (id), plans (id) and/or skills
    (name) — the master chooses per credential whatever makes sense (§7.1)."""
    platform = request.app.state.platform
    _master(request)
    cred = platform.store.get_credential(cred_id)
    if cred is None or cred["scope"] != "org":
        raise ApiProblem(404, "credential not found", code="credential_not_found")
    platform.store.set_credential_grants(
        cred_id,
        [{"subject_type": g.subject_type, "subject_id": g.subject_id} for g in payload.grants],
    )
    return {"id": cred_id, "grants": platform.store.list_credential_grants(cred_id)}
