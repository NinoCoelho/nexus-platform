# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Remote Chrome extension routes: /ext/* (authenticated, user-scoped),
GET /downloads/chrome and dispatch of the ``page`` tool coming from the bridge."""

from __future__ import annotations

import datetime as _dt
import os
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from .auth import Principal, require_principal
from .errors import ApiProblem
from .security import gen_token, sha256_hex
from .ext_hub import (
    UNSUPPORTED_ACTIONS,
    ExtBusy,
    ExtensionHub,
    ExtOffline,
    ExtTimeout,
)

router = APIRouter()

MAX_WAIT_S = 30.0
_MAX_RESULT_CHARS = 8_000_000  # base64 screenshot fits; the rest is cut on the client


def _principal(request: Request) -> Principal:
    return require_principal(request.app.state.platform.auth, request)


def _hub(request: Request) -> ExtensionHub:
    return request.app.state.platform.ext_hub


class ResultPayload(BaseModel):
    id: str
    ok: bool = True
    result: Any = None
    error: dict[str, Any] | None = None


def _require_extension(platform: Any, user_id: str) -> None:
    """Group permission `can_extension` (default allowed)."""
    from .capabilities import flag_allowed

    user = platform.store.get_user(user_id)
    plan = platform.store.get_plan(str((user or {}).get("plan_id") or ""))
    if not flag_allowed(plan, "can_extension"):
        raise ApiProblem(
            403, "the Chrome extension is not enabled for your group — ask your admin",
            code="feature_disabled", params={"feature": "can_extension"},
        )


@router.get("/ext/ping")
def ext_ping(request: Request, client: str = "") -> dict[str, Any]:
    platform = request.app.state.platform
    principal = _principal(request)
    _require_extension(platform, principal.user_id)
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
    """Sliding session: with a valid Bearer, issues a new token (the old one
    expires on its own). The extension renews mid-TTL while in use."""
    platform = request.app.state.platform
    principal = _principal(request)
    user = platform.store.get_user(principal.user_id)
    if not user or user["status"] != "active":
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return platform.auth._issue_session(user, request.headers.get("user-agent", ""))


# ── Extension pairing (short code → device token) ────────────────────────────
# Principle: inside the extension there is only ONE persistent secret, the
# device token (kind="chrome", revocable). Password, SSO and code only serve to
# obtain it. It does NOT authenticate the general API (auth.py excludes it): it only
# exchanges for a short JWT at /ext/device-token.
PAIR_KIND = "chrome"
PAIR_CODE_TTL_MIN = 10
PAIR_MAX_ACTIVE = 3
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # without 0/O/1/I
_PAIR_WINDOW_S = 60.0
_PAIR_MAX_PER_WINDOW = 5
_PAIR_MAX_GLOBAL_PER_WINDOW = 40
_attempts: dict[str, deque[float]] = defaultdict(deque)
_global_attempts: deque[float] = deque()


def _normalize_code(raw: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())


def _hit(bucket: deque[float], limit: int, now: float) -> bool:
    """Records an attempt; True if the window limit was exceeded."""
    while bucket and now - bucket[0] > _PAIR_WINDOW_S:
        bucket.popleft()
    bucket.append(now)
    return len(bucket) > limit


def _check_pair_rate(request: Request) -> None:
    now = time.monotonic()
    ip = request.client.host if request.client else "?"
    if _hit(_attempts[ip], _PAIR_MAX_PER_WINDOW, now) or _hit(
        _global_attempts, _PAIR_MAX_GLOBAL_PER_WINDOW, now
    ):
        raise ApiProblem(429, "too many attempts", code="pair_rate_limited")
    if len(_attempts) > 4096:  # hygiene: doesn't grow without bound
        for k in [k for k, q in _attempts.items() if not q or now - q[-1] > _PAIR_WINDOW_S]:
            _attempts.pop(k, None)


class PairPayload(BaseModel):
    code: str
    name: str | None = None
    client_version: str | None = None


class DeviceTokenPayload(BaseModel):
    device_token: str
    client_version: str | None = None


_VERSION_RE = re.compile(r"^\d+(\.\d+){0,3}$")


def _clean_version(raw: str | None) -> str | None:
    """Version reported by the client (only digits and dots, at most 4 parts)."""
    v = (raw or "").strip()
    return v if v and len(v) <= 32 and _VERSION_RE.match(v) else None


# Re-authentication to generate a code (step-up): someone with only an open session (e.g.
# an unlocked computer) cannot create a permanent device. The password becomes
# a short ticket, bound to the user AND the current session; it is valid for generating other
# codes for REAUTH_TTL_S (the "generate another" does not ask for the password again).
# In memory: the gateway is a single process; restarting just asks for the password again.
REAUTH_TTL_S = 120.0
_reauth: dict[str, tuple[str, str | None, float]] = {}


class ReauthPayload(BaseModel):
    password: str


class PairCodePayload(BaseModel):
    ticket: str = ""


@router.post("/ext/reauth")
def ext_reauth(payload: ReauthPayload, request: Request) -> dict[str, Any]:
    """Checks the logged-in user's password and returns a ticket of {REAUTH_TTL_S:.0f}s."""
    platform = request.app.state.platform
    principal = _principal(request)
    platform.auth.reauthenticate(principal.user_id, payload.password)
    return _issue_ticket(principal.user_id, principal.session_id)


def _issue_ticket(user_id: str, session_id: str | None) -> dict[str, Any]:
    now = time.monotonic()
    for k in [k for k, v in _reauth.items() if v[2] <= now]:  # higiene
        _reauth.pop(k, None)
    ticket = gen_token(24)
    _reauth[sha256_hex(ticket)] = (user_id, session_id, now + REAUTH_TTL_S)
    expires_at = (
        _dt.datetime.now(_dt.UTC) + _dt.timedelta(seconds=REAUTH_TTL_S)
    ).isoformat()
    return {"ticket": ticket, "expires_at": expires_at}


# Same step-up for Entra ID accounts (no usable password): a popup signs in again at Entra,
# the OIDC callback marks the flow, and the dialog that started it polls for the ticket.
REAUTH_FLOW_TTL_S = 300.0


@dataclass
class ReauthFlow:
    user_id: str
    session_id: str | None
    started: float  # wall clock, compared with the token's auth_time
    deadline: float  # monotonic
    state: str  # "" until the URL is built
    done: bool = False
    error: str = ""


reauth_flows: dict[str, ReauthFlow] = {}  # flow id -> flow


def flow_by_state(state: str) -> ReauthFlow | None:
    now = time.monotonic()
    return next(
        (f for f in reauth_flows.values() if state and f.state == state and f.deadline > now), None
    )


def _can_reauth_with_entra(request: Request, user_id: str) -> bool:
    ent = request.app.state.platform.enterprise
    return bool(ent.oidc_config().ready and ent.estore.get_identity(user_id))


@router.get("/ext/reauth/methods")
def ext_reauth_methods(request: Request) -> dict[str, Any]:
    principal = _principal(request)
    cfg = request.app.state.platform.enterprise.oidc_config()
    return {"oidc": _can_reauth_with_entra(request, principal.user_id), "label": cfg.label}


@router.post("/ext/reauth/oidc")
async def ext_reauth_oidc_begin(request: Request) -> dict[str, Any]:
    from .oidc import OidcError

    platform = request.app.state.platform
    principal = _principal(request)
    if not _can_reauth_with_entra(request, principal.user_id):
        raise ApiProblem(400, "no Entra identity on this account", code="reauth_no_identity")
    identity = platform.enterprise.estore.get_identity(principal.user_id)
    try:
        url = await platform.enterprise.oidc.begin(
            str(request.base_url),
            "reauth",
            {"prompt": "login", "login_hint": str(identity["upn"])},
        )
    except OidcError as exc:
        raise ApiProblem(exc.status, f"oidc failed: {exc.code}", code="oidc_exchange_failed") from exc
    now = time.monotonic()
    for k, f in list(reauth_flows.items()):  # one pending flow per session; drop expired
        if f.deadline <= now or (f.user_id, f.session_id) == (principal.user_id, principal.session_id):
            reauth_flows.pop(k, None)
    flow_id = gen_token(24)
    reauth_flows[flow_id] = ReauthFlow(
        user_id=principal.user_id,
        session_id=principal.session_id,
        started=time.time(),
        deadline=now + REAUTH_FLOW_TTL_S,
        state=parse_qs(urlparse(url).query)["state"][0],
    )
    return {"flow_id": flow_id, "url": url}


@router.post("/ext/reauth/oidc/{flow_id}")
def ext_reauth_oidc_poll(flow_id: str, request: Request) -> dict[str, Any]:
    """``pending`` until the popup returns; then the ticket, once."""
    principal = _principal(request)
    flow = reauth_flows.get(flow_id)
    if (
        flow is None
        or flow.deadline <= time.monotonic()
        or (flow.user_id, flow.session_id) != (principal.user_id, principal.session_id)
    ):
        raise ApiProblem(403, "reauthentication expired", code="reauth_required")
    if flow.error:
        reauth_flows.pop(flow_id, None)
        raise ApiProblem(403, f"reauthentication failed: {flow.error}", code=flow.error)
    if not flow.done:
        return {"status": "pending"}
    reauth_flows.pop(flow_id, None)
    return {"status": "done", **_issue_ticket(flow.user_id, flow.session_id)}


def _require_reauth(principal: Principal, ticket: str) -> None:
    entry = _reauth.get(sha256_hex(ticket)) if ticket else None
    if (
        entry is None
        or entry[2] <= time.monotonic()
        or entry[0] != principal.user_id
        or entry[1] != principal.session_id
    ):
        raise ApiProblem(403, "reauthentication required", code="reauth_required")


@router.post("/ext/pair-code")
def ext_pair_code(payload: PairCodePayload, request: Request) -> dict[str, Any]:
    """Generates the pairing code (requires recent re-authentication, via the web)."""
    platform = request.app.state.platform
    principal = _principal(request)
    _require_extension(platform, principal.user_id)
    _require_reauth(principal, payload.ticket)
    store = platform.store
    store.prune_pairing_codes()
    if store.count_active_pairing_codes(principal.user_id, PAIR_KIND) >= PAIR_MAX_ACTIVE:
        raise ApiProblem(429, "too many active pairing codes", code="pair_codes_limit")
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    expires_at = (
        _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=PAIR_CODE_TTL_MIN)
    ).isoformat()
    store.create_pairing_code(sha256_hex(raw), principal.user_id, PAIR_KIND, expires_at)
    return {"code": f"{raw[:4]}-{raw[4:]}", "expires_at": expires_at}


@router.post("/ext/pair")
def ext_pair(payload: PairPayload, request: Request) -> dict[str, Any]:
    """Exchanges the code for a device token + a short JWT. NO auth."""
    _check_pair_rate(request)
    platform = request.app.state.platform
    code = _normalize_code(payload.code)
    # Uniform error: nonexistent, expired, used and malformed are indistinguishable.
    if len(code) != 8:
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    row = platform.store.consume_pairing_code(sha256_hex(code), PAIR_KIND)
    if not row:
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    user = platform.store.get_user(str(row["user_id"]))
    if not user or user["status"] != "active":
        raise ApiProblem(400, "invalid pairing code", code="pair_code_invalid")
    _require_extension(platform, str(user["id"]))
    device_id = f"dev-{secrets.token_hex(5)}"
    device_token = gen_token(32)
    name = (payload.name or "Chrome").strip()[:60] or "Chrome"
    platform.store.create_device(
        device_id=device_id,
        user_id=str(user["id"]),
        name=name,
        kind=PAIR_KIND,
        token_hash=sha256_hex(device_token),
        expires_at=None,
    )
    platform.store.touch_device(device_id, _clean_version(payload.client_version))
    session = platform.auth._issue_session(user, request.headers.get("user-agent", ""))
    return {
        "device_id": device_id,
        "device_token": device_token,  # only once; the database stores only the hash
        "token": session["token"],
        "expires_at": session["expires_at"],
        "user": session["user"],
    }


def _device_from_token(request: Request, token: str) -> dict[str, Any]:
    platform = request.app.state.platform
    device = (
        platform.store.get_active_device_by_token_hash(sha256_hex(token), kinds=(PAIR_KIND,))
        if token
        else None
    )
    if device is None:
        raise ApiProblem(401, "device revoked", code="device_revoked")
    return device


@router.post("/ext/device-token")
def ext_device_token(payload: DeviceTokenPayload, request: Request) -> dict[str, Any]:
    """Silent renewal: device token → 30-min JWT. NO auth.

    Revoked/nonexistent → 401 ``device_revoked`` (the extension goes back to pairing)."""
    platform = request.app.state.platform
    device = _device_from_token(request, payload.device_token)
    user = platform.store.get_user(str(device["user_id"]))
    if not user or user["status"] != "active":
        raise ApiProblem(401, "device revoked", code="device_revoked")
    _require_extension(platform, str(user["id"]))
    platform.store.touch_device(str(device["device_id"]), _clean_version(payload.client_version))
    return platform.auth._issue_session(user, request.headers.get("user-agent", ""))


@router.post("/ext/unpair")
def ext_unpair(payload: DeviceTokenPayload, request: Request) -> dict[str, bool]:
    """"Sign out" in the extension: revokes its own device (the secret is the credential)."""
    platform = request.app.state.platform
    device = _device_from_token(request, payload.device_token)
    platform.store.revoke_device(str(device["device_id"]))
    return {"ok": True}


@router.get("/ext/devices")
def ext_devices(request: Request) -> list[dict[str, Any]]:
    """User's paired extensions (Settings → Devices)."""
    principal = _principal(request)
    return request.app.state.platform.store.list_devices_of_kind(principal.user_id, PAIR_KIND)


@router.delete("/ext/devices/{device_id}")
def ext_device_revoke(device_id: str, request: Request) -> dict[str, bool]:
    principal = _principal(request)
    store = request.app.state.platform.store
    mine = {d["device_id"] for d in store.list_devices_of_kind(principal.user_id, PAIR_KIND)}
    if device_id not in mine:  # another user's = nonexistent (without leaking)
        raise ApiProblem(404, "device not found", code="device_not_found")
    store.revoke_device(device_id)
    return {"ok": True}


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code}}, status_code=status
    )


async def server_page(
    hub: ExtensionHub, user_id: str, args: dict[str, Any], timeout_ms: int
) -> JSONResponse:
    """Dispatch of the ``page`` tool (called by /internal/bridge/dispatch)."""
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


# --- package download --------------------------------------------------------
_ZIP_RE = re.compile(r"^nexus-chrome-[\w.\-]+\.zip$")


def chrome_dist_dir() -> Path:
    override = os.environ.get("NEXUS_PLATFORM_CHROME_DIST")
    if override:
        return Path(override)
    # routes_extension.py → nexus_platform_server → src → server → <repo root>
    return Path(__file__).resolve().parents[3] / "chrome" / "dist"


def _version_key(p: Path) -> tuple[int, ...]:
    nums = re.findall(r"\d+", p.stem)
    return tuple(int(n) for n in nums)


def _latest_chrome_zip() -> Path:
    dist = chrome_dist_dir()
    zips = sorted(
        (p for p in dist.glob("nexus-chrome-*.zip") if _ZIP_RE.match(p.name)),
        key=_version_key,
    ) if dist.is_dir() else []
    if not zips:
        raise ApiProblem(404, "extension package not available on this server", code="ext_package_unavailable")
    return zips[-1]


@router.get("/downloads/chrome")
def download_chrome() -> FileResponse:
    latest = _latest_chrome_zip()
    return FileResponse(latest, media_type="application/zip", filename=latest.name)


@router.get("/downloads/chrome/info")
def download_chrome_info() -> dict[str, Any]:
    """Version of the package the server offers (Settings shows it and compares with the installed one)."""
    latest = _latest_chrome_zip()
    version = ".".join(str(n) for n in _version_key(latest))
    return {"version": version, "filename": latest.name, "size": latest.stat().st_size}


def install_cors(app: Any) -> None:
    """Optional CORS for explicit ``chrome-extension://<id>`` origins.

    Extensions with host permission for the origin don't need CORS; this only
    exists for those who prefer to list the ID. Never ``*``; no cookie
    credentials (auth is Bearer)."""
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
