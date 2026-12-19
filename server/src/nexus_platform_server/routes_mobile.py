# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Pareamento do app iOS: QR (código curto) → token de dispositivo → JWT curto.

Mesmo desenho da extensão Chrome (`routes_extension.py`), com ``kind="ios"``:
o app NÃO tem login por senha. Quem gera o código é a web, depois de o usuário
confirmar a senha (tíquete de reautenticação, o mesmo do Chrome); o QR leva o
endereço do servidor e o código. O único segredo persistente no aparelho é o
token de dispositivo (hash no banco, revogável em Configurações → Dispositivos);
ele só serve para renovar o JWT de 30 min — `PAIRED_CLIENT_KINDS` o exclui da API.
"""

from __future__ import annotations

import datetime as _dt
import secrets
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from pydantic import BaseModel

from . import routes_extension as ext
from .errors import ApiProblem
from .security import gen_token, sha256_hex

router = APIRouter()

KIND = "ios"
QR_SCHEME = "nexusplatform-mobile"


def _server_url(request: Request) -> str:
    """Endereço que o celular deve usar: [server] public_url, senão a origem desta requisição
    (respeita X-Forwarded-* de um proxy, ex. tailscale serve)."""
    configured = (request.app.state.platform.config.public_url or "").strip().rstrip("/")
    if configured:
        return configured
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    return f"{proto}://{host}".rstrip("/")


def qr_payload(server_url: str, code: str) -> str:
    """Conteúdo do QR: endereço + código embutidos (a pessoa nunca os vê nem digita)."""
    return f"{QR_SCHEME}://pair?server={quote(server_url, safe='')}&code={quote(code, safe='')}"


class PairPayload(BaseModel):
    code: str
    name: str | None = None
    client_version: str | None = None


class DeviceTokenPayload(BaseModel):
    device_token: str
    client_version: str | None = None


@router.post("/mobile/pair-code")
def mobile_pair_code(payload: ext.PairCodePayload, request: Request) -> dict[str, Any]:
    """Gera o código do QR (exige a senha confirmada na web: tíquete de reauth)."""
    platform = request.app.state.platform
    principal = ext._principal(request)
    ext._require_reauth(principal, payload.ticket)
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
    # `code` fica só para testes/diagnóstico; a UI desenha `qr` e não mostra texto algum.
    return {"qr": qr_payload(_server_url(request), code), "code": code, "expires_at": expires_at}


@router.post("/mobile/pair")
def mobile_pair(payload: PairPayload, request: Request) -> dict[str, Any]:
    """Troca o código por token de dispositivo + JWT curto. SEM auth."""
    ext._check_pair_rate(request)
    platform = request.app.state.platform
    code = ext._normalize_code(payload.code)
    if len(code) != 8:  # erro uniforme: inexistente/expirado/usado/malformado
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    row = platform.store.consume_pairing_code(sha256_hex(code), KIND)
    if not row:
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    user = platform.store.get_user(str(row["user_id"]))
    if not user or user["status"] != "active":
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    device_id = f"dev-{secrets.token_hex(5)}"
    device_token = gen_token(32)
    name = (payload.name or "iPhone").strip()[:60] or "iPhone"
    platform.store.create_device(
        device_id=device_id,
        user_id=str(user["id"]),
        name=name,
        kind=KIND,
        token_hash=sha256_hex(device_token),
        expires_at=None,
    )
    platform.store.touch_device(device_id, ext._clean_version(payload.client_version))
    session = platform.auth._issue_session(user, request.headers.get("user-agent", ""))
    return {
        "device_id": device_id,
        "device_token": device_token,  # uma única vez; o banco guarda só o hash
        "token": session["token"],
        "expires_at": session["expires_at"],
        "user": session["user"],
    }


def _device(request: Request, token: str) -> dict[str, Any]:
    device = (
        request.app.state.platform.store.get_active_device_by_token_hash(
            sha256_hex(token), kinds=(KIND,)
        )
        if token
        else None
    )
    if device is None:
        raise ApiProblem(401, "device revoked", code="device_revoked")
    return device


@router.post("/mobile/device-token")
def mobile_device_token(payload: DeviceTokenPayload, request: Request) -> dict[str, Any]:
    """Renovação silenciosa: token de dispositivo → JWT de 30 min. SEM auth."""
    platform = request.app.state.platform
    device = _device(request, payload.device_token)
    user = platform.store.get_user(str(device["user_id"]))
    if not user or user["status"] != "active":
        raise ApiProblem(401, "device revoked", code="device_revoked")
    platform.store.touch_device(str(device["device_id"]), ext._clean_version(payload.client_version))
    return platform.auth._issue_session(user, request.headers.get("user-agent", ""))


@router.post("/mobile/unpair")
def mobile_unpair(payload: DeviceTokenPayload, request: Request) -> dict[str, bool]:
    """"Sair" no app: revoga o próprio dispositivo (o segredo é a credencial)."""
    device = _device(request, payload.device_token)
    request.app.state.platform.store.revoke_device(str(device["device_id"]))
    return {"ok": True}


@router.get("/mobile/devices")
def mobile_devices(request: Request) -> list[dict[str, Any]]:
    principal = ext._principal(request)
    return request.app.state.platform.store.list_devices_of_kind(principal.user_id, KIND)


@router.delete("/mobile/devices/{device_id}")
def mobile_device_revoke(device_id: str, request: Request) -> dict[str, bool]:
    principal = ext._principal(request)
    store = request.app.state.platform.store
    mine = {d["device_id"] for d in store.list_devices_of_kind(principal.user_id, KIND)}
    if device_id not in mine:  # de outro usuário = inexistente (sem vazar)
        raise ApiProblem(404, "device not found", code="device_not_found")
    store.revoke_device(device_id)
    return {"ok": True}
