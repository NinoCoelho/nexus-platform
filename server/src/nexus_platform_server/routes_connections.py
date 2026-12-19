# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Admin-defined connections (MCP servers / REST APIs), granted per group.

``/admin/connections`` is master-only; ``/api/connections`` lists, for any user,
the names/types they were granted (no config, no secrets). Secret values are
write-only (invariant no. 15), exactly like org service credentials. Every
mutation pushes the new overlay to the affected live workers.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import connections as C
from .auth import Principal
from .errors import ApiProblem
from .security import fernet_for

user_router = APIRouter(prefix="/api/connections")
admin_router = APIRouter(prefix="/admin/connections")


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
    return fernet_for(request.app.state.platform.auth._secret)


class ConnectionPayload(BaseModel):
    name: str = Field(min_length=1, max_length=48)
    type: str = "mcp"
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class AccessPayload(BaseModel):
    groups: list[str]


class EnabledPayload(BaseModel):
    enabled: bool


async def _push(request: Request) -> None:
    """Best-effort: tell every live worker to re-sync its overlay."""
    sup = request.app.state.platform.supervisor
    resync = getattr(sup, "resync_connections", None)
    if resync is not None:
        await resync()


@user_router.get("")
def list_my_connections(request: Request) -> list[dict[str, Any]]:
    platform = request.app.state.platform
    principal = _principal(request)
    user = platform.store.get_user(principal.user_id)
    if user is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return [
        {"name": r["name"], "type": r["type"]}
        for r in platform.store.resolve_connections_for_user(user)
    ]


@admin_router.get("")
def list_connections(request: Request) -> list[dict[str, Any]]:
    platform = request.app.state.platform
    _master(request)
    return [
        C.public_view(r, platform.store.list_connection_access(r["id"]))
        for r in platform.store.list_connections()
    ]


class InspectPayload(BaseModel):
    base_url: str = ""  # no spec given: probe the usual OpenAPI locations under it
    spec_url: str = ""
    spec: str | dict[str, Any] | None = None
    spec_headers: dict[str, str] = Field(default_factory=dict)


@admin_router.post("/inspect-api")
async def inspect_api(payload: InspectPayload, request: Request) -> dict[str, Any]:
    """Preview the operations of an OpenAPI spec (URL or pasted) for the picker."""
    from platform_core.connections import openapi_adapter as oa

    _master(request)
    try:
        if payload.spec:
            spec = oa.load_spec_text(payload.spec) if isinstance(payload.spec, str) else payload.spec
        elif payload.spec_url:
            spec = await oa.fetch_spec(payload.spec_url, payload.spec_headers)
        elif payload.base_url:
            found_url, spec = await oa.discover_spec(payload.base_url, payload.spec_headers)
        else:
            raise oa.ApiConnectionError("give a spec_url, a base_url to probe, or paste the spec")
        ops, base = oa.parse_spec(spec)
    except oa.ApiConnectionError as e:
        raise ApiProblem(422, str(e), code="spec_invalid") from e
    out: dict[str, Any] = {"base_url": base or payload.base_url, "operations": [o.public() for o in ops]}
    if not payload.spec and not payload.spec_url and payload.base_url:
        out["spec_url"] = found_url
    return out


@admin_router.put("")
async def put_connection(payload: ConnectionPayload, request: Request) -> dict[str, Any]:
    """Create/replace by name. Masked values keep the stored secret."""
    platform = request.app.state.platform
    _master(request)
    f = _fernet(request)
    existing = next((r for r in platform.store.list_connections() if r["name"] == payload.name), None)
    old_secrets: dict[str, str] = {}
    if existing is not None:
        if existing["type"] != payload.type:
            raise ApiProblem(422, "type cannot change; delete and recreate", code="connection_type_locked")
        old_secrets = C.decrypt_secrets(f, existing["secrets_enc"])
    try:
        cfg = C.validate_config(payload.type, payload.name, payload.config)
        cfg, secrets = C.split_secrets(cfg, old_secrets)
    except C.ConnectionConfigError as e:
        raise ApiProblem(422, str(e), code="connection_invalid") from e
    conn_id = platform.store.upsert_connection(
        existing["id"] if existing else f"conn-{uuid.uuid4().hex[:10]}",
        payload.name, payload.type, json.dumps(cfg), C.encrypt_secrets(f, secrets), payload.enabled,
    )
    await _push(request)
    return {"id": conn_id, "name": payload.name}


@admin_router.delete("/{conn_id}", status_code=204)
async def delete_connection(conn_id: str, request: Request) -> None:
    platform = request.app.state.platform
    _master(request)
    if platform.store.get_connection(conn_id) is None:
        raise ApiProblem(404, "connection not found", code="connection_not_found")
    platform.store.delete_connection(conn_id)
    await _push(request)


@admin_router.patch("/{conn_id}/enabled")
async def set_enabled(conn_id: str, payload: EnabledPayload, request: Request) -> dict[str, Any]:
    platform = request.app.state.platform
    _master(request)
    if platform.store.get_connection(conn_id) is None:
        raise ApiProblem(404, "connection not found", code="connection_not_found")
    platform.store.set_connection_enabled(conn_id, payload.enabled)
    await _push(request)
    return {"id": conn_id, "enabled": payload.enabled}


@admin_router.put("/{conn_id}/access")
async def set_access(conn_id: str, payload: AccessPayload, request: Request) -> dict[str, Any]:
    """Groups (plan ids) allowed to use the connection; ``"*"`` = every group."""
    platform = request.app.state.platform
    _master(request)
    if platform.store.get_connection(conn_id) is None:
        raise ApiProblem(404, "connection not found", code="connection_not_found")
    platform.store.set_connection_access(conn_id, payload.groups)
    await _push(request)
    return {"id": conn_id, "access": platform.store.list_connection_access(conn_id)}
