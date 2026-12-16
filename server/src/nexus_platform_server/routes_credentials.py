"""Service credentials (§7.1) — API keys/tokens/logins de serviço, escopos
``org`` (master) e ``user`` (privado), com grants por usuário/plano/skill.

Valores são **write-only por construção** (invariante nº 15): nunca
retornados por API — nem ao master; a listagem devolve só metadados. A
resolução acontece server-side no spawn do worker (supervisor injeta o set
entitulado no env, memory-only, referência por nome).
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


def _stamp(iso: str) -> float:
    import datetime as _dt

    try:
        d = _dt.datetime.fromisoformat(iso)
    except ValueError:
        return 0.0
    return (d if d.tzinfo else d.replace(tzinfo=_dt.UTC)).timestamp()


def _origin_of(cred: dict[str, Any]) -> str:
    if cred["scope"] == "user":
        return "user"
    return "org"


# ---- superfície do usuário -------------------------------------------------


@user_router.get("")
def list_my_credentials(request: Request) -> list[dict[str, Any]]:
    """Metadados das credenciais que o turno do usuário resolve: privadas +
    org concedidas a ele (direto/plano) + org concedidas a skills (§7.1)."""
    platform = request.app.state.platform
    principal = _principal(request)
    user = platform.store.get_user(principal.user_id)
    if user is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    out: list[dict[str, Any]] = []
    started = platform.supervisor.worker_started_at(principal.user_id)
    for cred in platform.store.resolve_credentials_for_user(user):
        out.append({
            # True: o worker atual já tem o valor; False: criada/alterada depois do
            # spawn (só vale numa sessão nova); None: sem worker — vale no próximo.
            "active": None if started is None else _stamp(cred["updated_at"]) <= started,
            "id": cred["id"],
            "name": cred["name"],
            "kind": cred["kind"],
            "origin": _origin_of(cred),
            "updated_at": cred["updated_at"],
        })
    return out


@user_router.post("", status_code=201)
def create_my_credential(payload: CredentialPayload, request: Request) -> dict[str, Any]:
    """Cria credencial PRIVADA do usuário (para as skills dele — §7.1)."""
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
    """Atualiza valor/kind de credencial própria (editar substitui — §7.1)."""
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


# ---- superfície do master (org) --------------------------------------------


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
    """Cria/atualiza credencial org (por nome). Valor substituído, nunca lido."""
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
    """Grants da credencial org: usuários (id), planos (id) e/ou skills
    (nome) — o master escolhe por credencial o que fizer sentido (§7.1)."""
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
