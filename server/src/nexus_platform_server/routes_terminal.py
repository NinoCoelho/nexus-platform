# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/terminal — auditoria do terminal executado no servidor (sandbox).

Somente master. Só leitura: o registro é gravado pelo gateway no despacho
(`relay._server_terminal`), nunca pelo cliente.
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from .auth import Principal
from .errors import ApiProblem

admin_router = APIRouter(prefix="/admin/terminal")
user_router = APIRouter(prefix="/api/terminal")


def _master(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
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


# --- usuário: workspace do terminal no servidor --------------------------------
def _user_principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def _workspace_of(request: Request, user_id: str):
    from pathlib import Path

    user = request.app.state.platform.store.get_user(user_id)
    if not user:
        raise ApiProblem(404, "user not found", code="user_not_found")
    return Path(str(user["home_path"])) / "terminal-workspace"


@user_router.get("/workspace")
async def workspace_usage(request: Request) -> dict:
    """Uso e cota do /workspace do próprio usuário."""
    import asyncio

    from .terminal_sandbox import dir_size_bytes, terminal_policy

    principal = _user_principal(request)
    platform = request.app.state.platform
    user = platform.store.get_user(principal.user_id)
    plan = platform.store.get_plan(user["plan_id"]) if user and user.get("plan_id") else None
    policy = terminal_policy(plan)
    ws = _workspace_of(request, principal.user_id)
    used = await asyncio.to_thread(dir_size_bytes, ws) if ws.exists() else 0
    return {
        "enabled": policy is not None,
        "used_mb": round(used / (1024 * 1024), 2),
        "quota_mb": policy.disk_mb if policy else 0,
    }


@user_router.post("/workspace/clear")
async def clear_workspace(request: Request) -> dict:
    """Apaga TODO o conteúdo do /workspace do usuário (e para o contêiner dele).

    Só o próprio usuário, só o próprio workspace; jobs em segundo plano do
    contêiner são encerrados junto. Não toca o vault nem outros arquivos.
    """
    import asyncio
    import shutil

    principal = _user_principal(request)
    platform = request.app.state.platform
    ws = _workspace_of(request, principal.user_id)
    sandbox = getattr(platform, "terminal_sandbox", None)
    if sandbox is not None:
        await sandbox.remove(principal.user_id)

    def _wipe() -> int:
        removed = 0
        if not ws.is_dir() or ws.is_symlink():
            return 0
        for child in ws.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
            removed += 1
        return removed

    removed = await asyncio.to_thread(_wipe)
    return {"ok": True, "removed_entries": removed}
