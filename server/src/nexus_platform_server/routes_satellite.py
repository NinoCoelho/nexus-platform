"""§14.1 — card de onboarding do satélite: 'conectar meu computador'.

Para usuário COM `can_satellite` e SEM satélite conectado, o chat mostra o
card. O fluxo: `POST /api/satellite/pair` mints um device pro PRÓPRIO usuário
(token exibido UMA vez — hash no banco, nunca logado) com janela curta de
pareamento (15 min); o deep link `nexusplatform://pair?...` abre o app
satélite; o primeiro hello bem-sucedido consome a janela (o token vira o
credential de reconexão) e o card fecha sozinho — o estado `connected` vem do
mesmo RelayHub que alimenta as capability tags.

**Por que sem QR:** o card aparece no navegador DA MÁQUINA onde o satélite
vai rodar — deep link + copiar é o caminho direto; QR serviria ao fluxo
cross-device (parear o desktop a partir do celular), que não é o caso aqui, e
adicionaria uma dependência de renderização para nada. Revisitável no bloco D
quando o app satélite existir.

Sem `can_satellite`: `eligible=false` e o mint é 403 — negação limpa, sem
card, sem token.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request

from .auth import Principal
from .capabilities import plan_flags
from .errors import ApiProblem
from .security import gen_token, sha256_hex

router = APIRouter(prefix="/api/satellite")

# Janela do token de PAREAMENTO. Curto de propósito: é um convite de 15 min,
# não um credential. Depois do primeiro hello o device fica permanente.
PAIRING_WINDOW_MINUTES = 15


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def _satellite_enabled(platform: Any, user_id: str) -> bool:
    """can_satellite do plano (ausente = permitido) × bridge ligado."""
    user = platform.store.get_user(user_id)
    plan = platform.store.get_plan(str((user or {}).get("plan_id") or ""))
    if plan_flags(plan).get("can_satellite") is False:
        return False
    return bool(platform.config.bridge_tools)


def _connected(platform: Any, user_id: str) -> bool:
    return bool(platform.relay_hub.user_devices_connected(user_id))


@router.get("/onboarding")
def onboarding_status(request: Request) -> dict[str, Any]:
    principal = _principal(request)
    platform = request.app.state.platform
    return {
        "eligible": _satellite_enabled(platform, principal.user_id),
        "connected": _connected(platform, principal.user_id),
    }


@router.post("/pair")
def pair_satellite(request: Request) -> dict[str, Any]:
    """Mint de device para o usuário autenticado (§14.1 card).

    O token sai UMA vez nesta resposta e nunca é logado — o banco guarda só o
    hash. Janela curta: expira sem o primeiro hello; com ele, vira permanente.
    """
    principal = _principal(request)
    platform = request.app.state.platform
    if not _satellite_enabled(platform, principal.user_id):
        # Negação limpa: plano sem satélite (ou bridge desligado) não mints.
        raise ApiProblem(403, "satellite not enabled for this plan", code="satellite_not_enabled")

    import datetime as _dt

    device_id = f"dev-{uuid.uuid4().hex[:10]}"
    token = gen_token(24)
    expires_at = (
        _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=PAIRING_WINDOW_MINUTES)
    ).isoformat()
    platform.store.create_device(
        device_id=device_id,
        user_id=principal.user_id,
        name="satellite",
        kind="satellite",
        token_hash=sha256_hex(token),
        expires_at=expires_at,
    )
    gateway = str(platform.config.gateway_base_url).rstrip("/")
    deep_link = f"nexusplatform://pair?gateway={gateway}&token={token}&device={device_id}"
    return {
        "device_id": device_id,
        "deep_link": deep_link,
        "expires_at": expires_at,
        "token": token,  # uma única vez — o relo no banco é hash
    }


@router.get("/devices")
def list_my_devices(request: Request) -> list[dict[str, Any]]:
    """Satélites pareados do usuário (Configurações → Dispositivos).

    Convite de pareamento ainda não usado (sem ``last_seen``) não é dispositivo.
    """
    principal = _principal(request)
    platform = request.app.state.platform
    out = []
    for d in platform.store.list_devices(principal.user_id):
        if d.get("kind") != "satellite" or d.get("revoked_at") or not d.get("last_seen"):
            continue
        out.append(
            {
                "device_id": d["device_id"],
                "name": d.get("name") or "satellite",
                "last_seen": d.get("last_seen"),
                "connected": platform.relay_hub.is_connected(str(d["device_id"])),
            }
        )
    out.sort(key=lambda d: str(d["last_seen"]), reverse=True)
    return out


@router.delete("/devices/{device_id}")
async def revoke_my_device(device_id: str, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    platform = request.app.state.platform
    mine = {d["device_id"] for d in platform.store.list_devices(principal.user_id)}
    if device_id not in mine:  # de outro usuário = inexistente (sem vazar)
        raise ApiProblem(404, "device not found", code="device_not_found")
    revoked = platform.store.revoke_device(device_id)
    await platform.relay_hub.kick(device_id)
    return {"revoked": revoked}
