# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/socket — audit of the ``socket`` tool executed on the gateway. Master only, read-only."""

from __future__ import annotations

from fastapi import APIRouter, Request

from .errors import ApiProblem

admin_router = APIRouter(prefix="/admin/socket")


@admin_router.get("/audit")
def list_audit(request: Request, limit: int = 100, user_id: str | None = None) -> dict:
    platform = request.app.state.platform
    principal = platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return {"items": platform.store.list_socket_audit(limit=limit, user_id=user_id)}
