# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""§14.1 — satellite onboarding card: 'connect my computer'.

For a user WITH `can_satellite` and WITHOUT a connected satellite, the chat shows the
card (and Settings → Devices has the button). The flow, same as for Chrome and
the iPhone: the web confirms the PASSWORD (reauth ticket) and `POST /api/satellite/pair-code`
generates a 10-min, single-use code; the deep link `nexusplatform://pair?server=…&code=…`
opens the app, which exchanges the code for a device token at `POST /satellite/pair`
(token shown ONCE, hash in the DB, never in a URL); the first hello consumes the
window (the token becomes the reconnection credential) and the card closes by itself — the
`connected` state comes from the same RelayHub that feeds the capability tags.

**Why no QR:** the card shows up in the browser ON THE MACHINE where the satellite
will run — deep link + copy is the direct path; QR would serve the
cross-device flow (pairing the desktop from the phone), which is not the case here, and
would add a rendering dependency for nothing. Revisitable in block D
once the satellite app exists.

Without `can_satellite`: `eligible=false` and the mint is 403 — clean denial, no
card, no token.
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
public_router = APIRouter()  # /satellite/pair (no auth: the pairing code is the credential)

KIND = "satellite"


class SatellitePairPayload(BaseModel):
    code: str
    name: str | None = None
    # New client asks for a short access + rotating refresh. Absent = permanent token (old clients
    # don't know how to renew and would break in 15 min).
    refresh: bool = False


class SatellitePairCodePayload(ext.PairCodePayload):
    """Invite with the identity already chosen on the web (everything optional)."""

    alias: str | None = Field(default=None, max_length=60)
    tags: list[str] | None = Field(default=None, max_length=12)
    make_default: bool = False


class SatelliteRefreshPayload(BaseModel):
    device_id: str
    refresh_token: str

# PAIRING token window. Short on purpose: it is a 15-min invite,
# not a credential. After the first hello the device becomes permanent.
PAIRING_WINDOW_MINUTES = 15


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


# Tier B. A short access limits the damage of a leak; the refresh lasts a long time because a
# server/headless machine can be offline for days and must not require re-pairing (each rotation
# renews the window). The grace window covers a response lost on the network.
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
    """The plan's can_satellite (absent = allowed) × bridge on."""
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
    """Pairing invite: requires the PASSWORD confirmed on the web (reauth ticket).

    Returns a short single-use code (10 min) and the link that opens the app with it. The permanent
    token NEVER goes through a URL: the app exchanges the code for it at `POST /satellite/pair`.
    """
    principal = ext._principal(request)
    platform = request.app.state.platform
    ext._require_reauth(principal, payload.ticket)
    if not _satellite_enabled(platform, principal.user_id):
        # Clean denial: a plan without satellite (or bridge off) does not generate an invite.
        raise ApiProblem(403, "satellite not enabled for this plan", code="satellite_not_enabled")
    store = platform.store
    store.prune_pairing_codes()
    if store.count_active_pairing_codes(principal.user_id, KIND) >= ext.PAIR_MAX_ACTIVE:
        raise ApiProblem(429, "too many active pairing codes", code="pair_codes_limit")
    alias = (payload.alias or "").strip() or None
    if alias:
        if store.slugify_alias(alias) in ("", "server"):
            raise ApiProblem(400, "alias reserved or empty", code="alias_reserved")
        if store.alias_in_use(principal.user_id, alias):  # fail early: not in the app, minutes later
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
        "code": code,  # manual fallback (typed into the app); the button uses the deep_link
        "server": server,
        "expires_at": expires_at,
        "invite_id": invite_id,  # invite status (so the UI doesn't close on someone else's reconnection)
    }


@router.get("/invites/{invite_id}")
def satellite_invite_status(invite_id: str, request: Request) -> dict[str, Any]:
    """Invite status for WHOEVER generated it (session auth + invite owner).

    The UI polls this with the invite open: it closes only when THIS invite was
    consumed (new device joined), never because another device connected. The code
    itself never appears here — only the state (active|consumed|expired).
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
    """Exchanges the code for the device token. NO auth (the code is the credential)."""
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
    # Window until the first hello (the app connects right after); then it becomes permanent.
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
    # readable alias, unique per user (editable later); the agent uses it in `target`
    uid = str(user["id"])
    # identity chosen on the web (invite) overrides the computer name
    invite_alias = str((row or {}).get("alias") or "").strip()
    first = not platform.relay_hub.describe_devices(uid)  # before another paired satellite exists
    platform.store.assign_alias(uid, device_id, invite_alias or payload.name or "satellite")
    try:
        invite_tags = json.loads((row or {}).get("tags_json") or "[]")
    except ValueError:
        invite_tags = []
    make_default = bool((row or {}).get("make_default"))
    if invite_tags or make_default or first:
        # the first satellite becomes the default (tie-breaker when a second shows up)
        platform.store.update_device_profile(
            uid, device_id, tags=invite_tags or None, is_default=True if (make_default or first) else None
        )
    out: dict[str, Any] = {"device_id": device_id, "device_token": token}  # token: only once
    signer = getattr(platform.relay_hub, "signer", None)
    if signer is not None:  # gateway public key: the app pins it to verify commands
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
        # the pairing window is replaced by the access/refresh lifetime
        platform.store.mark_device_paired(device_id)
        out.update(refresh_token=refresh, expires_in=ACCESS_TTL_S)
    return out


_refresh_by_device: dict[str, deque[float]] = defaultdict(deque)
_refresh_by_ip: dict[str, deque[float]] = defaultdict(deque)
_REFRESH_PER_DEVICE = 12  # per minute: a legitimate client renews every ~15 min
_REFRESH_PER_IP = 300  # a fleet behind the same NAT


def _check_refresh_rate(request: Request, device_id: str) -> None:
    """Own limit (doesn't share a bucket with pairing: fleets renew in cycles)."""
    now = time.monotonic()
    ip = request.client.host if request.client else "?"
    if ext._hit(_refresh_by_device[device_id[:64]], _REFRESH_PER_DEVICE, now) or ext._hit(
        _refresh_by_ip[ip], _REFRESH_PER_IP, now
    ):
        raise ApiProblem(429, "too many attempts", code="refresh_rate_limited")
    for table in (_refresh_by_device, _refresh_by_ip):
        if len(table) > 4096:  # hygiene
            for k in [k for k, q in table.items() if not q or now - q[-1] > ext._PAIR_WINDOW_S]:
                table.pop(k, None)


@public_router.get("/satellite/server-key")
def satellite_server_key(request: Request) -> dict[str, Any]:
    """Public key that signs commands. Authenticated (device Bearer): a satellite paired
    before Tier C fetches it once and pins it; after that it only accepts commands carrying it."""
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
    """Exchanges the refresh for a new access+refresh pair (rotating). NO auth: the refresh is the credential.

    Uniform 401 for nonexistent/expired/revoked/reused. Reuse of the old refresh outside
    the grace window REVOKES the device (signal of a cloned token)."""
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
        await platform.relay_hub.kick(payload.device_id)  # drops the live connection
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
    """The user's paired satellites (Settings → Devices).

    A pairing invite not yet used (without ``last_seen``) is not a device.
    """
    principal = _principal(request)
    platform = request.app.state.platform
    out = []
    for d in platform.relay_hub.describe_devices(principal.user_id):
        out.append(
            {
                **d,
                "name": d.get("name") or "satellite",
                "connected": d["online"],  # compat with the old client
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
    """Alias, tags and default of a satellite (only the user's own)."""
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
    if device_id not in mine:  # another user's = nonexistent (without leaking)
        raise ApiProblem(404, "device not found", code="device_not_found")
    revoked = platform.store.revoke_device(device_id)
    await platform.relay_hub.kick(device_id)
    return {"revoked": revoked}
