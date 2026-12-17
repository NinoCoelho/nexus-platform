"""§14.1 — card de onboarding do satélite: 'conectar meu computador'.

Para usuário COM `can_satellite` e SEM satélite conectado, o chat mostra o
card (e Configurações → Dispositivos tem o botão). O fluxo, igual ao do Chrome e
do iPhone: a web confirma a SENHA (tíquete de reauth) e `POST /api/satellite/pair-code`
gera um código de 10 min, uso único; o deep link `nexusplatform://pair?server=…&code=…`
abre o app, que troca o código por um token de dispositivo em `POST /satellite/pair`
(token exibido UMA vez, hash no banco, nunca em URL); o primeiro hello consome a
janela (o token vira o credential de reconexão) e o card fecha sozinho — o estado
`connected` vem do mesmo RelayHub que alimenta as capability tags.

**Por que sem QR:** o card aparece no navegador DA MÁQUINA onde o satélite
vai rodar — deep link + copiar é o caminho direto; QR serviria ao fluxo
cross-device (parear o desktop a partir do celular), que não é o caso aqui, e
adicionaria uma dependência de renderização para nada. Revisitável no bloco D
quando o app satélite existir.

Sem `can_satellite`: `eligible=false` e o mint é 403 — negação limpa, sem
card, sem token.
"""

from __future__ import annotations

import datetime as _dt
import secrets
import uuid
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .auth import Principal
from .capabilities import plan_flags
from . import routes_extension as ext
from .errors import ApiProblem
from .routes_mobile import _server_url as server_url
from .security import gen_token, sha256_hex

router = APIRouter(prefix="/api/satellite")
public_router = APIRouter()  # /satellite/pair (sem auth: o código de pareamento é a credencial)

KIND = "satellite"


class SatellitePairPayload(BaseModel):
    code: str
    name: str | None = None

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
        "connected_count": len(platform.relay_hub.user_devices_connected(principal.user_id)),
    }


@router.post("/pair-code")
def satellite_pair_code(payload: ext.PairCodePayload, request: Request) -> dict[str, Any]:
    """Convite de pareamento: exige a SENHA confirmada na web (tíquete de reauth).

    Devolve um código curto de uso único (10 min) e o link que abre o app com ele. O token
    permanente NUNCA passa por URL: o app troca o código por ele em `POST /satellite/pair`.
    """
    principal = ext._principal(request)
    platform = request.app.state.platform
    ext._require_reauth(principal, payload.ticket)
    if not _satellite_enabled(platform, principal.user_id):
        # Negação limpa: plano sem satélite (ou bridge desligado) não gera convite.
        raise ApiProblem(403, "satellite not enabled for this plan", code="satellite_not_enabled")
    store = platform.store
    store.prune_pairing_codes()
    if store.count_active_pairing_codes(principal.user_id, KIND) >= ext.PAIR_MAX_ACTIVE:
        raise ApiProblem(429, "too many active pairing codes", code="pair_codes_limit")
    raw = "".join(secrets.choice(ext._CODE_ALPHABET) for _ in range(8))
    expires_at = (
        _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=ext.PAIR_CODE_TTL_MIN)
    ).isoformat()
    store.create_pairing_code(sha256_hex(raw), principal.user_id, KIND, expires_at)
    code = f"{raw[:4]}-{raw[4:]}"
    server = server_url(request)
    return {
        "deep_link": f"nexusplatform://pair?server={quote(server, safe='')}&code={quote(code, safe='')}",
        "code": code,  # fallback manual (digitar no app); o botão usa o deep_link
        "server": server,
        "expires_at": expires_at,
    }


@public_router.post("/satellite/pair")
def satellite_pair(payload: SatellitePairPayload, request: Request) -> dict[str, Any]:
    """Troca o código pelo token do dispositivo. SEM auth (o código é a credencial)."""
    ext._check_pair_rate(request)
    platform = request.app.state.platform
    code = ext._normalize_code(payload.code)
    row = (
        platform.store.consume_pairing_code(sha256_hex(code), KIND) if len(code) == 8 else None
    )
    user = platform.store.get_user(str(row["user_id"])) if row else None
    if not user or user["status"] != "active" or not _satellite_enabled(platform, str(user["id"])):
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    device_id = f"dev-{uuid.uuid4().hex[:10]}"
    token = gen_token(24)
    # Janela até o primeiro hello (o app conecta logo em seguida); depois fica permanente.
    expires_at = (
        _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=PAIRING_WINDOW_MINUTES)
    ).isoformat()
    platform.store.create_device(
        device_id=device_id,
        user_id=str(user["id"]),
        name=(payload.name or "satellite").strip()[:60] or "satellite",
        kind=KIND,
        token_hash=sha256_hex(token),
        expires_at=expires_at,
    )
    # alias legível e único por usuário (editável depois); o agente o usa em `target`
    platform.store.assign_alias(str(user["id"]), device_id, payload.name or "satellite")
    return {"device_id": device_id, "device_token": token}  # token: uma única vez


@router.get("/devices")
def list_my_devices(request: Request) -> list[dict[str, Any]]:
    """Satélites pareados do usuário (Configurações → Dispositivos).

    Convite de pareamento ainda não usado (sem ``last_seen``) não é dispositivo.
    """
    principal = _principal(request)
    platform = request.app.state.platform
    out = []
    for d in platform.relay_hub.describe_devices(principal.user_id):
        out.append(
            {
                **d,
                "name": d.get("name") or "satellite",
                "connected": d["online"],  # compat com o cliente antigo
            }
        )
    out.sort(key=lambda d: str(d["last_seen"]), reverse=True)
    return out


class DeviceProfilePayload(BaseModel):
    alias: str | None = Field(default=None, max_length=60)
    tags: list[str] | None = Field(default=None, max_length=12)
    default: bool | None = None


@router.patch("/devices/{device_id}")
def update_my_device(
    device_id: str, payload: DeviceProfilePayload, request: Request
) -> dict[str, Any]:
    """Alias, tags e padrão de um satélite (só do próprio usuário)."""
    principal = _principal(request)
    platform = request.app.state.platform
    err = platform.store.update_device_profile(
        principal.user_id,
        device_id,
        alias=payload.alias,
        tags=payload.tags,
        is_default=payload.default,
    )
    if err == "not_found":
        raise ApiProblem(404, "device not found", code="device_not_found")
    if err:
        raise ApiProblem(409, "alias unavailable", code=err)
    return {
        "device": next(
            (
                d
                for d in platform.relay_hub.describe_devices(principal.user_id)
                if d["device_id"] == device_id
            ),
            None,
        )
    }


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
