# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/google — a user's Google accounts (OAuth) and /admin/google (config).

The consent starts with an authenticated ``POST /google/connect`` that returns the Google
URL and sets a short-lived HttpOnly cookie. The callback is public by nature: the
single-use ``state`` binds it to the user and the cookie binds it to the browser that
started it. Secrets are write-only; tokens never appear in any response.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from . import google_ops, google_ops_files, google_ops_work
from .auth import Principal
from .capabilities import flag_allowed
from .enterprise_config import GoogleConfig
from .errors import ApiProblem
from .google import GoogleError
from .m365_ops import OpError
from .routes_identity import _apply, _suggested_redirect
from .routes_m365 import _ent, _master, _platform, _principal

router = APIRouter()
log = logging.getLogger(__name__)

OPS = {**google_ops.OPS, **google_ops_files.OPS, **google_ops_work.OPS}
NONCE_COOKIE = "nexus_google_connect"
_LOCAL_RE = re.compile(r"^http://(localhost|127\.0\.0\.1)(:\d+)?/")


class GooglePayload(BaseModel):
    enabled: bool | None = None
    client_id: str | None = Field(default=None, max_length=200)
    client_secret_credential: str | None = Field(default=None, max_length=80)
    redirect_uri: str | None = Field(default=None, max_length=400)
    allow_write: bool | None = None
    packs: list[str] | None = None
    max_attachment_mb: int | None = Field(default=None, ge=1, le=100)
    max_accounts_per_user: int | None = Field(default=None, ge=1, le=20)
    client_secret: str | None = Field(default=None, max_length=4000)  # write-only


class ConnectBody(BaseModel):
    account: str = Field(default="", max_length=320)  # e-mail to reconnect; empty = pick one


class DefaultBody(BaseModel):
    id: str = Field(max_length=255)


def _allowed(request: Request, user_id: str, *flags: str) -> bool:
    store = _platform(request).store
    user = store.get_user(user_id) or {}
    plan = store.get_plan(str(user.get("plan_id") or ""))
    return user.get("role") == "master" or all(flag_allowed(plan, f) for f in flags)


def _flag_ok(request: Request, principal: Principal) -> bool:
    return principal.role == "master" or _allowed(request, principal.user_id, "can_google")


def _require_flag(request: Request, principal: Principal) -> None:
    if not _flag_ok(request, principal):
        raise ApiProblem(
            403, "Google is not enabled for your group — ask your admin",
            code="feature_disabled", params={"feature": "can_google"},
        )


def _problem(exc: GoogleError) -> ApiProblem:
    return ApiProblem(exc.status, f"google: {exc.code}", code=f"google_{exc.code}")


def _back(error: str = "") -> RedirectResponse:
    target = f"/?google_error={quote(error)}" if error else "/?google=connected"
    resp = RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})
    resp.delete_cookie(NONCE_COOKIE, path="/google")
    return resp


# --- user ----------------------------------------------------------------------


@router.get("/google/status")
def google_status(request: Request) -> dict[str, Any]:
    principal = _principal(request)
    return {**_ent(request).google.status(principal.user_id), "allowed": _flag_ok(request, principal)}


@router.post("/google/connect")
def google_connect(request: Request, response: Response, body: ConnectBody | None = None) -> dict[str, Any]:
    principal = _principal(request)
    _require_flag(request, principal)
    ent = _ent(request)
    base = str(request.base_url)
    try:
        url, nonce = ent.google.begin(principal.user_id, base, login_hint=body.account if body else "")
    except GoogleError as exc:
        raise _problem(exc) from exc
    response.set_cookie(
        NONCE_COOKIE, nonce, max_age=600, path="/google", httponly=True,
        samesite="lax",  # the return from Google is a cross-site top-level GET: strict would drop it
        secure=ent.google.redirect_uri(ent.google_config(), base).startswith("https://"),
    )
    return {"url": url}


@router.get("/google/callback")
async def google_callback(
    request: Request, code: str = "", state: str = "", error: str = ""
) -> RedirectResponse:
    if error or not code or not state:
        return _back("idp_denied" if error else "state")
    try:
        await _ent(request).google.complete(code, state, request.cookies.get(NONCE_COOKIE, ""))
    except GoogleError as exc:
        log.info("google: connect refused (%s)", exc.code)  # never the code/token/Google body
        return _back(exc.code)
    # the callback names no user: everyone blocked on a Google sign-in gets one probe
    request.app.state.platform.events.release("auth:google")
    return _back()


@router.get("/google/browse/{what}")
async def google_browse(
    request: Request, what: Literal["drives", "folders"], account: str, drive_id: str = "me", folder_id: str = "",
) -> dict[str, Any]:
    """Drive > folder picker of the workflow editor, read as one of the user's accounts."""
    principal = _principal(request)
    _require_flag(request, principal)
    ent = _ent(request)
    try:
        if not ent.google_config().ready:
            raise GoogleError("not_enabled", "Google connector is off", 404)
        op = "gdrive_drives" if what == "drives" else "gdrive_folders"
        row = _gate(request, principal.user_id, op, account)
        async with ent.http_factory() as http:
            return await OPS[op].run(ent.google.client(http, principal.user_id, row),
                                     {"folder_id": folder_id or (drive_id if drive_id != "me" else "root")})
    except GoogleError as exc:
        raise _problem(exc) from exc
    except OpError as exc:
        log.info("google: browse %s failed: status=%s reason=%s", what, exc.status, exc.graph_code or "-")
        # Google's 401 is not the platform session's: the web client would sign the user out
        raise ApiProblem(409 if exc.status == 401 else exc.status, str(exc), code="google_browse_failed") from exc


@router.put("/google/default")
def google_default(body: DefaultBody, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    if not _ent(request).estore.google_set_default(principal.user_id, body.id):
        raise _problem(GoogleError("account_not_connected", status=404))
    return google_status(request)


@router.delete("/google/accounts/{sub}")
async def google_disconnect(sub: str, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    return {"disconnected": await _ent(request).google.disconnect(principal.user_id, sub)}


# --- admin ---------------------------------------------------------------------


def _view(request: Request) -> dict[str, Any]:
    ent = _ent(request)
    cfg = ent.google_config()
    return {
        "enabled": cfg.enabled,
        "ready": cfg.ready,
        "client_id": cfg.client_id,
        "client_secret_credential": cfg.client_secret_credential,
        "secret_configured": ent.secret_configured(cfg.client_secret_credential),
        "redirect_uri": cfg.redirect_uri,
        "redirect_uri_effective": ent.google.redirect_uri(cfg, str(request.base_url)),
        "redirect_uri_suggested": _suggested_redirect(request, "/google/callback"),
        "allow_write": cfg.allow_write,
        "packs": list(cfg.active_packs),
        "available_packs": sorted(cfg.PACKS),
        "max_attachment_mb": cfg.max_attachment_mb,
        "max_accounts_per_user": cfg.max_accounts_per_user,
        "scopes": list(cfg.scopes),
    }


@router.get("/admin/google")
def get_google(request: Request) -> dict[str, Any]:
    _master(request)
    return _view(request)


@router.put("/admin/google")
def put_google(payload: GooglePayload, request: Request) -> dict[str, Any]:
    _master(request)
    ent = _ent(request)
    credential = payload.client_secret_credential or ent.google_config().client_secret_credential
    others = {
        ent.oidc_config().client_secret_credential, ent.m365_config().client_secret_credential,
        ent.sp_config().client_secret_credential,
    }
    if credential in others:  # would send (or overwrite) another provider's secret
        raise ApiProblem(409, "this secret belongs to another app setup", code="google_shared_secret")
    _apply(request, "google", payload, GoogleConfig, ent.google_config())
    return _view(request)


@router.post("/admin/google/check")
async def check_google(request: Request) -> dict[str, Any]:
    """Setup checks: ``status`` + a hint code the UI translates. Google has no app-only token
    for this kind of client, so the credentials are probed with a bogus code: ``invalid_grant``
    means Google accepted the client, ``invalid_client`` that it did not."""
    principal = _master(request)
    ent = _ent(request)
    cfg = ent.google_config()

    def chk(cid: str, status: str, hint: str = "", detail: str = "") -> dict[str, str]:
        return {"id": cid, "status": status, "hint": hint, "detail": detail}

    redirect = ent.google.redirect_uri(cfg, str(request.base_url))
    secret = ent.credential_value(cfg.client_secret_credential)
    checks = [chk("config", "ok") if cfg.client_id else chk("config", "fail", "config_missing")]
    if not secret:
        checks.append(chk("secret", "fail", "no_secret"))
    elif not cfg.client_id:
        checks.append(chk("secret", "skip", "config_first"))
    else:
        checks.append(chk("secret", *await _probe_client(ent, cfg, secret, redirect)))
    if redirect.startswith("http://") and not _LOCAL_RE.match(redirect):
        checks.append(chk("redirect", "fail", "redirect_http", redirect))
    else:
        checks.append(chk("redirect", "ok", detail=redirect))
    # Consent: what the config asks for vs what the ADMIN's own accounts granted.
    accounts = [a for a in ent.estore.google_accounts(principal.user_id) if a["state"] == "ok"]
    missing = [ent.google.missing_scopes(a) for a in accounts]
    if not accounts:
        checks.append(chk("consent", "skip", "not_connected"))
    elif all(missing):
        checks.append(chk("consent", "fail", "missing_consent", " ".join(min(missing, key=len))))
    else:
        checks.append(chk("consent", "ok"))
    can_enable = all(c["status"] == "ok" for c in checks if c["id"] in ("config", "secret", "redirect"))
    return {"checks": checks, "can_enable": can_enable, "redirect_uri": redirect}


async def _probe_client(ent: Any, cfg: GoogleConfig, secret: str, redirect: str) -> tuple[str, str]:
    try:
        async with ent.http_factory() as http:
            resp = await http.post(cfg.token_url, data={
                "client_id": cfg.client_id, "client_secret": secret, "grant_type": "authorization_code",
                "code": "nexus-setup-check", "redirect_uri": redirect,
            })
        body = resp.json()
        code = str(body.get("error") or "") if isinstance(body, dict) else ""
    except (httpx.HTTPError, ValueError):
        return "fail", "unreachable"
    if code == "invalid_grant":
        return "ok", ""
    return ("fail", "redirect_mismatch") if code == "redirect_uri_mismatch" else ("fail", "client_refused")


# --- worker (ephemeral instance token) -------------------------------------------


def _gate(request: Request, user_id: str, op: str, account: str) -> dict[str, Any]:
    """Every check that does not need Google. Returns the account the operation acts as.
    The worker runs it (``resolve``) before it bothers the human with an approval card, and it
    runs again on the call itself."""
    google, cfg = _ent(request).google, _ent(request).google_config()
    spec = OPS[op]
    if spec.pack and spec.pack not in cfg.active_packs:
        raise GoogleError("pack_disabled", f"the '{spec.pack}' feature is not enabled by the admin", 403)
    if spec.write and not cfg.allow_write:
        raise GoogleError("write_disabled", "write access to Google is disabled by the admin", 403)
    row = google.resolve(user_id, account, write=spec.write)
    if row["state"] != "ok":
        raise GoogleError("not_connected", f"the connection of {row['email']} expired; reconnect it", 409)
    if not set(spec.scopes) & set(str(row["scopes"]).split()):
        raise GoogleError("scope_not_granted", f"{row['email']} did not grant this permission; reconnect it", 403)
    if spec.pack == "chat" and not row["hd"]:
        raise GoogleError("workspace_required", "Google Chat needs a Google Workspace account", 409)
    return row


_WANT_EVENTS = {"mail.received", "mail.sent", "calendar.upcoming", "file.changed"}
_MAX_WANTS = 32
_DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _want(raw: Any) -> dict[str, Any]:
    """One declared need, validated and reduced to the known keys. Raises ValueError."""
    if not isinstance(raw, dict) or raw.get("event") not in _WANT_EVENTS:
        raise ValueError("unknown event")
    out: dict[str, Any] = {"event": raw["event"]}
    account = raw.get("account")
    if account is not None:
        if not isinstance(account, str) or not 0 < len(account) <= 320:
            raise ValueError("account must be an e-mail")
        out["account"] = account
    if out["event"] == "calendar.upcoming":
        mb = raw.get("minutes_before", 10)
        if isinstance(mb, bool) or not isinstance(mb, int) or not 1 <= mb <= 1440:
            raise ValueError("minutes_before must be 1..1440")
        out["minutes_before"] = mb
    if out["event"] == "file.changed":
        drive = raw.get("drive_id")
        if not isinstance(drive, str) or not _DRIVE_ID_RE.match(drive) or not account:
            raise ValueError("file.changed needs account and a valid drive_id")
        out["drive_id"] = drive
    return out


@router.put("/internal/google/triggers")
async def internal_google_triggers(request: Request) -> JSONResponse:
    """The worker declares which Google events its enabled workflows need, so the poller only
    watches those users. Declaration only: the real checks are the poller's, on every pass."""
    from .llm_proxy import _instance_handle

    handle, error = _instance_handle(request)
    if error is not None:
        return error
    if not _allowed(request, handle.user_id, "can_google", "can_workflows"):
        return JSONResponse({"ok": False, "error": "feature_disabled"}, status_code=403)
    try:
        body = await request.json()
        raw = body["wants"]
        if not isinstance(raw, list) or len(raw) > _MAX_WANTS:
            raise ValueError(f"wants must be a list (max {_MAX_WANTS})")
        wants = [_want(w) for w in raw]
    except (KeyError, TypeError):
        return JSONResponse({"ok": False, "error": "wants must be a list"}, status_code=422)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)
    _ent(request).estore.google_set_wants(handle.user_id, wants)
    request.app.state.platform.events.release("workflow:", handle.user_id)  # sent on every workflow change
    return JSONResponse({"ok": True, "wants": len(wants)})


@router.post("/internal/google/{op}")
async def internal_google(op: str, request: Request) -> JSONResponse:
    """One endpoint per allowlisted operation. The worker never holds a Google token."""
    from .llm_proxy import _instance_handle

    handle, error = _instance_handle(request)
    if error is not None:
        return error

    def fail(status: int, message: str, code: str = "") -> JSONResponse:
        body = {"ok": False, "error": message} | ({"code": code} if code else {})
        # Google's 401 is about the Google account, not about this instance's token
        return JSONResponse(body, status_code=409 if status == 401 else status)

    uid, ent = handle.user_id, _ent(request)
    if not _allowed(request, uid, "can_google"):
        return fail(403, "Google is not enabled for your group (can_google)", "feature_disabled")
    cfg = ent.google_config()
    if not cfg.ready:
        return fail(404, "Google connector is off", "not_enabled")
    try:
        args = await request.json()
    except ValueError:
        args = {}
    args = args if isinstance(args, dict) else {}
    account = str(args.pop("account", "") or "")
    if op == "accounts":
        rows = ent.estore.google_accounts(uid)
        return JSONResponse({"ok": True, "accounts": [
            {"email": a["email"], "default": bool(a["is_default"]), "workspace": bool(a["hd"]),
             "connected": a["state"] == "ok"} for a in rows]})
    target = str(args.get("op") or "") if op == "resolve" else op
    if target not in OPS:
        return fail(404, "unknown operation")
    try:
        row = _gate(request, uid, target, account)
        if op == "resolve":
            return JSONResponse({"ok": True, "account": row["email"], "workspace": bool(row["hd"])})
        async with ent.http_factory() as http:
            result = await OPS[op].run(ent.google.client(http, uid, row), args)
    except GoogleError as exc:
        return fail(exc.status, exc.detail or exc.code, exc.code)
    except OpError as exc:
        if exc.graph_code:
            log.info("google: %s failed: status=%s reason=%s", op, exc.status, exc.graph_code)  # never the body
        return fail(exc.status, str(exc), getattr(exc, "code", ""))
    if OPS[op].write:
        log.info("google: write %s by user %s", op, uid)  # audit trail, no content
    return JSONResponse({"ok": True, "account": row["email"], **result})
