# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""iOS app pairing: QR (short code) → device token → short-lived JWT.

Same design as the Chrome extension (`routes_extension.py`), with ``kind="ios"``:
the app has NO password login. Whoever generates the code is the web, after the user
confirms their password (re-authentication ticket, same as Chrome); the QR carries the
server address and the code. The only persistent secret on the device is the
device token (hash in the DB, revocable in Settings → Devices);
it only serves to renew the 30-min JWT — `PAIRED_CLIENT_KINDS` excludes it from the API.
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
    """Address the phone should use: [server] public_url, otherwise this request's origin
    (honors X-Forwarded-* from a proxy, e.g. tailscale serve — only when public_url is unset;
    set [server] public_url in production: a client-supplied Host/X-Forwarded-Host would
    otherwise decide where the pairing QR points)."""
    configured = (request.app.state.platform.config.public_url or "").strip().rstrip("/")
    if configured:
        return configured
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    return f"{proto}://{host}".rstrip("/")


def qr_payload(server_url: str, code: str) -> str:
    """QR content: address + code embedded (the person never sees or types them)."""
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
    """Generates the QR code (requires the password confirmed on the web: reauth ticket)."""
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
    # `code` stays only for tests/diagnostics; the UI draws `qr` and shows no text.
    return {"qr": qr_payload(_server_url(request), code), "code": code, "expires_at": expires_at}


@router.post("/mobile/pair")
def mobile_pair(payload: PairPayload, request: Request) -> dict[str, Any]:
    """Exchanges the code for a device token + short-lived JWT. NO auth."""
    ext._check_pair_rate(request)
    platform = request.app.state.platform
    code = ext._normalize_code(payload.code)
    if len(code) != 8:  # uniform error: nonexistent/expired/used/malformed
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    row = platform.store.consume_pairing_code(sha256_hex(code), KIND)
    if not row:
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    user = platform.store.get_user(str(row["user_id"]))
    if not user or user["status"] != "active":
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    return issue_device(request, user, payload.name, payload.client_version)


def issue_device(
    request: Request, user: dict[str, Any], name: str | None, client_version: str | None
) -> dict[str, Any]:
    """Registers an iOS device for `user` and returns what `/mobile/pair` returns."""
    platform = request.app.state.platform
    device_id = f"dev-{secrets.token_hex(5)}"
    device_token = gen_token(32)
    name = (name or "iPhone").strip()[:60] or "iPhone"
    platform.store.create_device(
        device_id=device_id,
        user_id=str(user["id"]),
        name=name,
        kind=KIND,
        token_hash=sha256_hex(device_token),
        expires_at=None,
    )
    platform.store.touch_device(device_id, ext._clean_version(client_version))
    session = platform.auth._issue_session(user, request.headers.get("user-agent", ""))
    return {
        "device_id": device_id,
        "device_token": device_token,  # only once; the DB stores only the hash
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
    """Silent renewal: device token → 30-min JWT. NO auth."""
    platform = request.app.state.platform
    device = _device(request, payload.device_token)
    user = platform.store.get_user(str(device["user_id"]))
    if not user or user["status"] != "active":
        raise ApiProblem(401, "device revoked", code="device_revoked")
    platform.store.touch_device(str(device["device_id"]), ext._clean_version(payload.client_version))
    return platform.auth._issue_session(user, request.headers.get("user-agent", ""))


@router.post("/mobile/unpair")
def mobile_unpair(payload: DeviceTokenPayload, request: Request) -> dict[str, bool]:
    """"Sign out" in the app: revokes the device itself (the secret is the credential)."""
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
    if device_id not in mine:  # another user's = nonexistent (no leak)
        raise ApiProblem(404, "device not found", code="device_not_found")
    store.revoke_device(device_id)
    return {"ok": True}
