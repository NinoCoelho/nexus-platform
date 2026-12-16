"""Rotas da extensão Chrome remota: /ext/* (autenticadas, escopo do usuário),
GET /downloads/chrome e o despacho da tool ``page`` vindo do bridge."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from .auth import Principal, require_principal
from .errors import ApiProblem
from .ext_hub import (
    UNSUPPORTED_ACTIONS,
    ExtBusy,
    ExtensionHub,
    ExtOffline,
    ExtTimeout,
)

router = APIRouter()

MAX_WAIT_S = 30.0
_MAX_RESULT_CHARS = 8_000_000  # screenshot base64 cabe; o resto é cortado no cliente


def _principal(request: Request) -> Principal:
    return require_principal(request.app.state.platform.auth, request)


def _hub(request: Request) -> ExtensionHub:
    return request.app.state.platform.ext_hub


class ResultPayload(BaseModel):
    id: str
    ok: bool = True
    result: Any = None
    error: dict[str, Any] | None = None


@router.get("/ext/ping")
def ext_ping(request: Request, client: str = "") -> dict[str, Any]:
    platform = request.app.state.platform
    principal = _principal(request)
    platform.ext_hub.touch(principal.user_id, client)
    return {
        "ok": True,
        "page_tool": "page" in platform.config.bridge_tools,
    }


@router.get("/ext/commands")
async def ext_commands(request: Request, client: str = "", wait: float = 25.0) -> dict[str, Any]:
    principal = _principal(request)
    wait = min(max(wait, 0.0), MAX_WAIT_S)
    commands = await _hub(request).poll(principal.user_id, client, wait)
    return {"commands": commands}


@router.post("/ext/results")
async def ext_results(payload: ResultPayload, request: Request) -> dict[str, bool]:
    principal = _principal(request)
    if len(str(payload.result)) > _MAX_RESULT_CHARS:
        raise ApiProblem(413, "result too large", code="ext_result_too_large")
    body = {"ok": payload.ok, "result": payload.result, "error": payload.error}
    if not _hub(request).submit(principal.user_id, payload.id, body):
        raise ApiProblem(404, "unknown or expired command", code="ext_command_unknown")
    return {"ok": True}


@router.post("/ext/refresh")
def ext_refresh(request: Request) -> dict[str, Any]:
    """Sessão deslizante: com um Bearer válido, emite um token novo (o antigo
    expira sozinho). A extensão renova no meio do TTL enquanto está em uso."""
    platform = request.app.state.platform
    principal = _principal(request)
    user = platform.store.get_user(principal.user_id)
    if not user or user["status"] != "active":
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return platform.auth._issue_session(user, request.headers.get("user-agent", ""))


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code}}, status_code=status
    )


async def server_page(
    hub: ExtensionHub, user_id: str, args: dict[str, Any], timeout_ms: int
) -> JSONResponse:
    """Despacho da tool ``page`` (chamado por /internal/bridge/dispatch)."""
    action = str(args.get("action") or "")
    if action in UNSUPPORTED_ACTIONS:
        return _err(
            400, "unsupported_action",
            f"action '{action}' is not available in the remote extension",
        )
    try:
        result = await hub.dispatch(user_id, args, timeout_ms)
    except ExtOffline:
        return _err(
            409, "extension_offline",
            "the user's Chrome extension is not connected — ask them to open the "
            "Nexus panel in Chrome and sign in",
        )
    except ExtBusy:
        return _err(429, "extension_busy", "too many pending commands in the extension")
    except ExtTimeout:
        return _err(504, "timeout", "the extension did not respond in time (the user may have ignored the confirmation)")
    ok = bool(result.get("ok"))
    payload: dict[str, Any] = {"ok": ok}
    if ok:
        payload["result"] = result.get("result")
    else:
        payload["error"] = result.get("error") or {
            "code": "execution_failed", "message": "the extension reported a failure",
        }
    return JSONResponse(payload, status_code=200)


# --- download do pacote ------------------------------------------------------
_ZIP_RE = re.compile(r"^nexus-chrome-[\w.\-]+\.zip$")


def chrome_dist_dir() -> Path:
    override = os.environ.get("NEXUS_PLATFORM_CHROME_DIST")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3].parent / "chrome" / "dist"


def _version_key(p: Path) -> tuple[int, ...]:
    nums = re.findall(r"\d+", p.stem)
    return tuple(int(n) for n in nums)


@router.get("/downloads/chrome")
def download_chrome() -> FileResponse:
    dist = chrome_dist_dir()
    zips = sorted(
        (p for p in dist.glob("nexus-chrome-*.zip") if _ZIP_RE.match(p.name)),
        key=_version_key,
    ) if dist.is_dir() else []
    if not zips:
        raise ApiProblem(404, "extension package not available on this server", code="ext_package_unavailable")
    latest = zips[-1]
    return FileResponse(latest, media_type="application/zip", filename=latest.name)


def install_cors(app: Any) -> None:
    """CORS opcional para origens ``chrome-extension://<id>`` explícitas.

    Extensões com host permission da origem não precisam de CORS; isto só
    existe para quem preferir listar o ID. Nunca ``*``; sem credenciais de
    cookie (auth é Bearer)."""
    raw = os.environ.get("NEXUS_PLATFORM_EXT_ORIGINS", "")
    origins = [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]
    if not origins:
        return
    from fastapi.middleware.cors import CORSMiddleware

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Nexus-Extension"],
        allow_credentials=False,
    )
