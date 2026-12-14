"""/admin/terminal — auditoria do terminal executado no servidor (sandbox).

Somente master. Só leitura: o registro é gravado pelo gateway no despacho
(`relay._server_terminal`), nunca pelo cliente.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from .auth import Principal

admin_router = APIRouter(prefix="/admin/terminal")


def _master(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise HTTPException(status_code=401, detail="unauthorized")
    if principal.role != "master":
        raise HTTPException(status_code=403, detail="master only")
    return principal


@admin_router.get("/audit")
def list_audit(request: Request, limit: int = 100, user_id: str | None = None) -> dict:
    _master(request)
    store = request.app.state.platform.store
    return {"items": store.list_terminal_audit(limit=limit, user_id=user_id)}


@admin_router.get("/status")
async def status(request: Request) -> dict:
    """Estado do sandbox: habilitado no config, Docker + imagem disponíveis."""
    _master(request)
    platform = request.app.state.platform
    sandbox = getattr(platform, "terminal_sandbox", None)
    if sandbox is None:
        return {"enabled": False, "available": False, "image": platform.config.terminal_image}
    return {
        "enabled": True,
        "available": await sandbox.available(),
        "image": sandbox.image,
    }
