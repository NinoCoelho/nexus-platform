# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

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
import json
import os
import secrets
import time
import uuid
from collections import defaultdict, deque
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
    # Cliente novo pede access curto + refresh rotativo. Ausente = token permanente (clientes
    # antigos não sabem renovar e quebrariam em 15 min).
    refresh: bool = False


class SatellitePairCodePayload(ext.PairCodePayload):
    """Convite com a identidade já escolhida na web (tudo opcional)."""

    alias: str | None = Field(default=None, max_length=60)
    tags: list[str] | None = Field(default=None, max_length=12)
    make_default: bool = False


class SatelliteRefreshPayload(BaseModel):
    device_id: str
    refresh_token: str

# Janela do token de PAREAMENTO. Curto de propósito: é um convite de 15 min,
# não um credential. Depois do primeiro hello o device fica permanente.
PAIRING_WINDOW_MINUTES = 15


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


# Tier B. Access curto limita o estrago de um vazamento; o refresh dura bastante porque um
# servidor/headless pode ficar offline por dias e não pode exigir repareamento (cada rotação
# renova a janela). A janela de graça cobre a resposta perdida na rede.
ACCESS_TTL_S = _env_int("NEXUS_SATELLITE_ACCESS_TTL_S", 15 * 60)
REFRESH_TTL_S = _env_int("NEXUS_SATELLITE_REFRESH_TTL_S", 90 * 24 * 3600)
REFRESH_GRACE_S = _env_int("NEXUS_SATELLITE_REFRESH_GRACE_S", 60)


def _iso_in(seconds: int) -> str:
    return (_dt.datetime.now(_dt.UTC) + _dt.timedelta(seconds=seconds)).isoformat()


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
def satellite_pair_code(payload: SatellitePairCodePayload, request: Request) -> dict[str, Any]:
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
    alias = (payload.alias or "").strip() or None
    if alias:
        if store.slugify_alias(alias) in ("", "server"):
            raise ApiProblem(400, "alias reserved or empty", code="alias_reserved")
        if store.alias_in_use(principal.user_id, alias):  # falha cedo: não no app, minutos depois
            raise ApiProblem(409, "alias already in use", code="alias_taken")
    raw = "".join(secrets.choice(ext._CODE_ALPHABET) for _ in range(8))
    expires_at = (
        _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=ext.PAIR_CODE_TTL_MIN)
    ).isoformat()
    invite_id = f"inv-{uuid.uuid4().hex[:12]}"
    store.create_pairing_code(
        sha256_hex(raw), principal.user_id, KIND, expires_at,
        alias=alias, tags=payload.tags, make_default=payload.make_default,
        invite_id=invite_id,
    )
    code = f"{raw[:4]}-{raw[4:]}"
    server = server_url(request)
    return {
        "deep_link": f"nexusplatform://pair?server={quote(server, safe='')}&code={quote(code, safe='')}",
        "code": code,  # fallback manual (digitar no app); o botão usa o deep_link
        "server": server,
        "expires_at": expires_at,
        "invite_id": invite_id,  # status do convite (p/ a UI não fechar por reconexão alheia)
    }


@router.get("/invites/{invite_id}")
def satellite_invite_status(invite_id: str, request: Request) -> dict[str, Any]:
    """Status do convite para QUEM o gerou (auth de sessão + dono do convite).

    A UI polla isto com o convite aberto: fecha apenas quando ESTE convite foi
    consumido (device novo entrou), nunca porque outro device conectou. O código
    em si nunca aparece aqui — só o estado (active|consumed|expired).
    """
    principal = _principal(request)
    row = request.app.state.platform.store.get_pairing_invite(invite_id)
    if not row or str(row.get("user_id")) != principal.user_id or row.get("kind") != KIND:
        raise ApiProblem(404, "invite not found", code="invite_not_found")
    now = _dt.datetime.now(_dt.UTC).isoformat()
    out: dict[str, Any] = {
        "expires_at": str(row.get("expires_at") or ""),
        "status": (
            "consumed" if row.get("used_at") else ("expired" if str(row.get("expires_at") or "") <= now else "active")
        ),
    }
    dev_id = str(row.get("consumed_device") or "")
    if out["status"] == "consumed" and dev_id:
        device = request.app.state.platform.store.get_device(principal.user_id, dev_id)
        out["device_id"] = dev_id
        out["device_alias"] = str((device or {}).get("alias") or "") if device else ""
    return out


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
    platform.store.set_pairing_consumed_device(sha256_hex(code), device_id)
    # alias legível e único por usuário (editável depois); o agente o usa em `target`
    uid = str(user["id"])
    # identidade escolhida na web (convite) vence o nome do computador
    invite_alias = str((row or {}).get("alias") or "").strip()
    first = not platform.relay_hub.describe_devices(uid)  # antes de existir outro satélite pareado
    platform.store.assign_alias(uid, device_id, invite_alias or payload.name or "satellite")
    try:
        invite_tags = json.loads((row or {}).get("tags_json") or "[]")
    except ValueError:
        invite_tags = []
    make_default = bool((row or {}).get("make_default"))
    if invite_tags or make_default or first:
        # o primeiro satélite vira o padrão (desempata quando surgir o segundo)
        platform.store.update_device_profile(
            uid, device_id, tags=invite_tags or None, is_default=True if (make_default or first) else None
        )
    out: dict[str, Any] = {"device_id": device_id, "device_token": token}  # token: uma única vez
    signer = getattr(platform.relay_hub, "signer", None)
    if signer is not None:  # chave pública do gateway: o app a fixa (pin) para verificar os comandos
        out["server_key"] = signer.public_info()
    if payload.refresh:
        refresh = gen_token(32)
        platform.store.set_device_session(
            device_id,
            access_hash=sha256_hex(token),
            access_expires_at=_iso_in(ACCESS_TTL_S),
            refresh_hash=sha256_hex(refresh),
            refresh_expires_at=_iso_in(REFRESH_TTL_S),
        )
        # a janela de pareamento é substituída pelo prazo do access/refresh
        platform.store.mark_device_paired(device_id)
        out.update(refresh_token=refresh, expires_in=ACCESS_TTL_S)
    return out


_refresh_by_device: dict[str, deque[float]] = defaultdict(deque)
_refresh_by_ip: dict[str, deque[float]] = defaultdict(deque)
_REFRESH_PER_DEVICE = 12  # por minuto: o legítimo renova a cada ~15 min
_REFRESH_PER_IP = 300  # uma frota atrás do mesmo NAT


def _check_refresh_rate(request: Request, device_id: str) -> None:
    """Limite próprio (não divide balde com o pareamento: frotas renovam em ciclo)."""
    now = time.monotonic()
    ip = request.client.host if request.client else "?"
    if ext._hit(_refresh_by_device[device_id[:64]], _REFRESH_PER_DEVICE, now) or ext._hit(
        _refresh_by_ip[ip], _REFRESH_PER_IP, now
    ):
        raise ApiProblem(429, "too many attempts", code="refresh_rate_limited")
    for table in (_refresh_by_device, _refresh_by_ip):
        if len(table) > 4096:  # higiene
            for k in [k for k, q in table.items() if not q or now - q[-1] > ext._PAIR_WINDOW_S]:
                table.pop(k, None)


@public_router.get("/satellite/server-key")
def satellite_server_key(request: Request) -> dict[str, Any]:
    """Chave pública que assina os comandos. Autenticado (Bearer do device): o satélite pareado
    antes do Tier C a busca uma vez e a fixa; depois disso só aceita comandos com ela."""
    platform = request.app.state.platform
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    device = (
        platform.store.get_active_device_by_token_hash(sha256_hex(token), kinds=(KIND,))
        if token else None
    )
    signer = getattr(platform.relay_hub, "signer", None)
    if device is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    if signer is None:
        raise ApiProblem(404, "signing not enabled", code="signing_disabled")
    return signer.public_info()


@public_router.post("/satellite/refresh")
async def satellite_refresh(payload: SatelliteRefreshPayload, request: Request) -> dict[str, Any]:
    """Troca o refresh por um novo par access+refresh (rotativo). SEM auth: o refresh é a credencial.

    Erro uniforme 401 para inexistente/expirado/revogado/reusado. Reuso do refresh antigo fora
    da janela de graça REVOGA o dispositivo (sinal de token clonado)."""
    _check_refresh_rate(request, payload.device_id)
    platform = request.app.state.platform
    access = gen_token(24)
    refresh = gen_token(32)
    row = platform.store.rotate_device_refresh(
        payload.device_id,
        sha256_hex(payload.refresh_token),
        access_hash=sha256_hex(access),
        access_expires_at=_iso_in(ACCESS_TTL_S),
        refresh_hash=sha256_hex(refresh),
        refresh_expires_at=_iso_in(REFRESH_TTL_S),
        grace_s=REFRESH_GRACE_S,
    )
    if row is not None and row.get("_reuse"):
        await platform.relay_hub.kick(payload.device_id)  # derruba a conexão viva
        row = None
    user = platform.store.get_user(str(row["user_id"])) if row else None
    if (
        not row
        or not user
        or user["status"] != "active"
        or not _satellite_enabled(platform, str(user["id"]))
    ):
        raise ApiProblem(401, "invalid refresh token", code="refresh_invalid")
    return {
        "device_id": payload.device_id,
        "device_token": access,
        "refresh_token": refresh,
        "expires_in": ACCESS_TTL_S,
    }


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
