# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/m365 — per-user Microsoft 365 connection (OAuth) and /admin/m365 (config).

The consent starts with an authenticated ``POST /m365/connect`` that returns the IdP
URL (the SPA navigates to it: a browser redirect cannot carry the bearer). The
callback is public by nature; the single-use ``state`` binds it to the user.
Secrets are write-only; tokens never appear in any response.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from .auth import Principal
from .capabilities import flag_allowed
from .errors import ApiProblem
from .graph import GraphClient, GraphError
from .m365 import M365Error
from .m365_ops import (
    OP_PACKS,
    READ_OPS,
    SHARED_MAIL_SCOPES,
    WRITE_OPS,
    WRITE_SCOPES,
    mailbox_of,
    OpError,
    mail_attachment,
    sp_browse,
    sp_read,
)
from .routes_identity import _apply, _suggested_redirect

router = APIRouter()
log = logging.getLogger(__name__)


class M365Payload(BaseModel):
    enabled: bool | None = None
    tenant: str | None = Field(default=None, max_length=200)
    client_id: str | None = Field(default=None, max_length=200)
    client_secret_credential: str | None = Field(default=None, max_length=80)
    redirect_uri: str | None = Field(default=None, max_length=400)
    allow_write: bool | None = None
    packs: list[str] | None = None
    max_attachment_mb: int | None = Field(default=None, ge=1, le=100)
    client_secret: str | None = Field(default=None, max_length=4000)  # write-only


def _platform(request: Request) -> Any:
    return request.app.state.platform


def _ent(request: Request) -> Any:
    return _platform(request).enterprise


def _principal(request: Request) -> Principal:
    principal = _platform(request).auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def _master(request: Request) -> Principal:
    principal = _principal(request)
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


def _flag_ok(request: Request, principal: Principal) -> bool:
    if principal.role == "master":
        return True
    platform = _platform(request)
    user = platform.store.get_user(principal.user_id)
    plan = platform.store.get_plan(str((user or {}).get("plan_id") or ""))
    return flag_allowed(plan, "can_m365")


def _require_flag(request: Request, principal: Principal) -> None:
    if not _flag_ok(request, principal):
        raise ApiProblem(
            403, "Microsoft 365 is not enabled for your group — ask your admin",
            code="feature_disabled", params={"feature": "can_m365"},
        )


def _problem(exc: M365Error) -> ApiProblem:
    return ApiProblem(exc.status, f"m365: {exc.code}", code=f"m365_{exc.code}")


def _back(ok: bool, error: str = "") -> RedirectResponse:
    target = "/?m365=connected" if ok else f"/?m365_error={quote(error)}"
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})


# --- user ----------------------------------------------------------------------


@router.get("/m365/status")
def m365_status(request: Request) -> dict[str, Any]:
    principal = _principal(request)
    # `allowed`: the user's group has can_m365 (the UI hides the card otherwise)
    return {**_ent(request).m365.status(principal.user_id), "allowed": _flag_ok(request, principal)}


@router.post("/m365/connect")
def m365_connect(request: Request) -> dict[str, Any]:
    principal = _principal(request)
    _require_flag(request, principal)
    try:
        url = _ent(request).m365.begin(principal.user_id, str(request.base_url))
    except M365Error as exc:
        raise _problem(exc) from exc
    return {"url": url}


@router.get("/m365/callback")
async def m365_callback(
    request: Request, code: str = "", state: str = "", error: str = ""
) -> RedirectResponse:
    if error or not code or not state:
        return _back(False, "idp_denied" if error else "state")
    try:
        user_id = await _ent(request).m365.complete(code, state)
    except M365Error as exc:
        log.info("m365: connect refused (%s)", exc.code)  # never the code/token/IdP body
        return _back(False, exc.code)
    _platform(request).events.release("auth:m365", user_id)
    return _back(True)


@router.get("/m365/browse/{what}")
async def m365_browse(
    request: Request, what: Literal["sites", "drives", "drive", "folders"],
    q: str = "", site_id: str = "", drive_id: str = "", item_id: str = "",
) -> dict[str, Any]:
    """Site > library > folder picker of the workflow editor, read as the signed-in user."""
    principal = _principal(request)
    _require_flag(request, principal)
    ent = _ent(request)
    if not ent.m365_config().ready:
        raise _problem(M365Error("not_enabled", "Microsoft 365 connector is off", 404))
    args = {"q": q, "site_id": site_id, "drive_id": drive_id, "item_id": item_id}
    try:
        async with ent.http_factory() as http:
            return await sp_browse(ent.m365.graph_for(http, principal.user_id), what, args)
    except M365Error as exc:
        log.info("m365: browse %s failed: %s", what, exc.code)
        raise _problem(exc) from exc
    except OpError as exc:
        log.info("m365: browse %s failed: status=%s code=%s request-id=%s", what, exc.status,
                 exc.graph_code or "-", exc.request_id or "-")  # never the body
        code = ("m365_unavailable" if exc.status >= 500 else
                {401: "m365_browse_denied", 403: "m365_browse_denied", 429: "m365_busy"}.get(
                    exc.status, "m365_browse_failed"))
        # Graph's 401 is not the platform session's: the web client would sign the user out
        status = 409 if exc.status == 401 else exc.status
        raise ApiProblem(status, str(exc), code=code, params={"request_id": exc.request_id}) from exc
    except GraphError as exc:
        log.info("m365: browse %s failed: %s", what, exc)  # our own text, never the body
        raise ApiProblem(502, "Microsoft 365 unreachable", code="m365_unavailable") from exc


@router.delete("/m365/connect")
def m365_disconnect(request: Request) -> dict[str, Any]:
    principal = _principal(request)
    return {"disconnected": _ent(request).m365.disconnect(principal.user_id)}


# --- admin ---------------------------------------------------------------------


def _view(request: Request) -> dict[str, Any]:
    ent = _ent(request)
    cfg = ent.m365_config()
    return {
        "enabled": cfg.enabled,
        "ready": cfg.ready,
        "tenant": cfg.tenant,
        "client_id": cfg.client_id,
        "client_secret_credential": cfg.client_secret_credential,
        "secret_configured": ent.secret_configured(cfg.client_secret_credential),
        "redirect_uri": cfg.redirect_uri,
        "redirect_uri_effective": ent.m365.redirect_uri(cfg, str(request.base_url)),
        "redirect_uri_suggested": _suggested_redirect(request),
        "allow_write": cfg.allow_write,
        "packs": list(cfg.active_packs),
        "available_packs": sorted(cfg.PACKS),
        "max_attachment_mb": cfg.max_attachment_mb,
        "scopes": list(cfg.scopes),
    }


@router.get("/admin/m365")
def get_m365(request: Request) -> dict[str, Any]:
    _master(request)
    return _view(request)


@router.put("/admin/m365")
def put_m365(payload: M365Payload, request: Request) -> dict[str, Any]:
    _master(request)
    _apply(request, "m365", payload, type(_ent(request).m365_config()), _ent(request).m365_config())
    return _view(request)


@router.post("/admin/m365/check")
async def check_m365(request: Request) -> dict[str, Any]:
    """Validates tenant/client/secret with a client_credentials token (no user needed)."""
    _master(request)
    ent = _ent(request)
    cfg = ent.m365_config()
    secret = ent.credential_value(cfg.client_secret_credential)
    steps: list[dict[str, Any]] = [
        {"id": "config", "ok": bool(cfg.tenant and cfg.client_id), "detail": ""},
        {"id": "secret", "ok": bool(secret), "detail": ""},
    ]
    if all(s["ok"] for s in steps):
        try:
            async with ent.http_factory() as http:
                await GraphClient(
                    http, tenant=cfg.tenant, client_id=cfg.client_id, client_secret=secret or "",
                    login_host=cfg.login_host, graph_base=cfg.graph_base,
                )._ensure_token()
            steps.append({"id": "token", "ok": True, "detail": ""})
        except GraphError as exc:
            steps.append({"id": "token", "ok": False, "detail": str(exc)})
    return {
        "ok": all(s["ok"] for s in steps),
        "steps": steps,
        **_wizard_checks(request, ent, cfg, steps),
    }


def _wizard_checks(request: Request, ent: Any, cfg: Any, steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Setup-wizard view of the checks: ``status`` + a hint code the UI translates.
    Never carries a secret, token or Microsoft response body (only codes and scope names)."""
    by = {s["id"]: s for s in steps}

    def chk(cid: str, status: str, hint: str = "", detail: str = "") -> dict[str, str]:
        return {"id": cid, "status": status, "hint": hint, "detail": detail}

    checks: list[dict[str, str]] = []
    if not (cfg.tenant and cfg.client_id):
        checks.append(chk("config", "fail", "config_missing"))
    else:
        checks.append(chk("config", "ok"))
    if not by["secret"]["ok"]:
        checks.append(chk("secret", "fail", "no_secret"))
    elif "token" not in by:
        checks.append(chk("secret", "skip", "config_first"))
    elif by["token"]["ok"]:
        checks.append(chk("secret", "ok"))
    else:
        checks.append(chk("secret", "fail", "token_refused", by["token"]["detail"]))
    base = str(request.base_url)
    redirect = ent.m365.redirect_uri(cfg, base)
    local = re.match(r"^http://(localhost|127\.0\.0\.1)(:\d+)?/", redirect)
    if redirect.startswith("http://") and not local:
        checks.append(chk("redirect", "fail", "redirect_http", redirect))
    else:
        checks.append(chk("redirect", "ok", detail=redirect))
    # Consent: compare what the config asks for with what the ADMIN's own connection received.
    uid = _principal(request).user_id
    row = ent.estore.m365_get_token(uid)
    if not row:
        checks.append(chk("consent", "skip", "not_connected"))
    else:
        have = {x.rsplit("/", 1)[-1].lower() for x in str(row["scopes"]).split()}
        missing = [x for x in cfg.scopes if x.lower() not in have and x.lower() != "offline_access"]
        if missing:
            checks.append(chk("consent", "fail", "missing_consent", " ".join(missing)))
        else:
            checks.append(chk("consent", "ok"))
    can_enable = all(c["status"] == "ok" for c in checks if c["id"] in ("config", "secret", "redirect"))
    return {"checks": checks, "can_enable": can_enable, "redirect_uri": redirect}


# --- worker (ephemeral instance token) -------------------------------------------


_WANT_EVENTS = {"mail.received", "mail.sent", "calendar.upcoming", "teams.message", "file.changed"}
_MAX_WANTS = 32
_WANT_ID_RE = re.compile(r"^[A-Za-z0-9_\-=+/.!,:$@ ]{1,512}$|^me$")


@router.put("/internal/m365/triggers")
async def internal_m365_triggers(request: Request) -> JSONResponse:
    """The worker declares which Microsoft 365 events its enabled workflows need, so the
    poller only watches those users. Declaration only: the real checks (connector on,
    account active, flags, token) are the poller's, on every pass."""
    from .llm_proxy import _instance_handle

    handle, error = _instance_handle(request)
    if error is not None:
        return error
    platform = _platform(request)
    user = platform.store.get_user(handle.user_id)
    plan = platform.store.get_plan(str((user or {}).get("plan_id") or ""))
    if not (user and user.get("role") == "master") and not (
        flag_allowed(plan, "can_m365") and flag_allowed(plan, "can_workflows")
    ):
        return JSONResponse({"ok": False, "error": "feature_disabled"}, status_code=403)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    raw = body.get("wants") if isinstance(body, dict) else None
    if not isinstance(raw, list) or len(raw) > _MAX_WANTS:
        return JSONResponse({"ok": False, "error": "wants must be a list (max 32)"}, status_code=422)
    wants: list[dict[str, Any]] = []
    for w in raw:
        ev = w.get("event") if isinstance(w, dict) else None
        if ev not in _WANT_EVENTS:
            return JSONResponse({"ok": False, "error": "unknown event"}, status_code=422)
        item: dict[str, Any] = {"event": ev}
        if ev in ("mail.received", "mail.sent"):
            try:
                box = mailbox_of(w)
            except OpError:
                return JSONResponse({"ok": False, "error": "mailbox must be an e-mail address"}, status_code=422)
            if box:
                item["mailbox"] = box
        if ev == "calendar.upcoming":
            mb = w.get("minutes_before", 10)
            if isinstance(mb, bool) or not isinstance(mb, int) or not 1 <= mb <= 1440:
                return JSONResponse({"ok": False, "error": "minutes_before must be 1..1440"}, status_code=422)
            item["minutes_before"] = mb
        elif ev in ("teams.message", "file.changed"):
            keys = (("chat_id",) if w.get("chat_id") else ("team_id", "channel_id")) if ev == "teams.message" else ("drive_id",)
            for k in keys:
                v = w.get(k)
                if not isinstance(v, str) or not _WANT_ID_RE.match(v):
                    return JSONResponse({"ok": False, "error": f"{ev} needs a valid {' + '.join(keys)}"}, status_code=422)
                item[k] = v
        if item not in wants:
            wants.append(item)
    platform.enterprise.estore.m365_set_wants(handle.user_id, wants)
    platform.events.release("workflow:", handle.user_id)  # sent on every workflow change
    return JSONResponse({"ok": True, "wants": len(wants)})


@router.post("/internal/m365/{op}")
async def internal_m365(op: str, request: Request) -> JSONResponse:
    """One endpoint per allowlisted operation. The worker never holds a Graph token."""
    from .llm_proxy import _instance_handle

    handle, error = _instance_handle(request)
    if error is not None:
        return error
    if op not in READ_OPS and op not in WRITE_OPS:
        return JSONResponse({"ok": False, "error": "unknown operation"}, status_code=404)
    platform = _platform(request)
    user = platform.store.get_user(handle.user_id)
    plan = platform.store.get_plan(str((user or {}).get("plan_id") or ""))
    if not (user and user.get("role") == "master") and not flag_allowed(plan, "can_m365"):
        return JSONResponse(
            {"ok": False, "error": "Microsoft 365 is not enabled for your group (can_m365)"},
            status_code=403,
        )
    ent = platform.enterprise
    cfg = ent.m365_config()
    if not cfg.ready:
        return JSONResponse({"ok": False, "error": "Microsoft 365 connector is off"}, status_code=404)
    try:
        args = await request.json()
    except ValueError:
        args = {}
    if not isinstance(args, dict):
        args = {}
    shared = args.get("mailbox") not in (None, "")
    if shared and op not in SHARED_MAIL_SCOPES:
        return JSONResponse(
            {"ok": False, "error": "this operation does not work on a shared mailbox", "code": "mailbox_unsupported"},
            status_code=400)
    if shared and "shared_mail" not in cfg.active_packs:
        return JSONResponse(
            {"ok": False, "error": "the 'shared_mail' feature is not enabled by the admin",
             "code": "pack_disabled"}, status_code=403)
    if OP_PACKS.get(op) and OP_PACKS[op] not in cfg.active_packs:
        return JSONResponse(
            {"ok": False, "error": f"the '{OP_PACKS[op]}' feature is not enabled by the admin",
             "code": "pack_disabled"}, status_code=403)
    if op in WRITE_OPS:
        # Defense in depth: the worker already asked the human; the gateway still requires the
        # admin switch and that THIS user consented to the write scope (else: reconnect).
        if not cfg.allow_write:
            return JSONResponse(
                {"ok": False, "error": "write access to Microsoft 365 is disabled by the admin",
                 "code": "write_disabled"}, status_code=403)
        if not ent.m365.has_scope(handle.user_id, WRITE_SCOPES[op]):
            return JSONResponse(
                {"ok": False, "error": "write permission not granted; the user must reconnect Microsoft 365",
                 "code": "write_not_granted"}, status_code=403)
    if shared and not any(ent.m365.has_scope(handle.user_id, s) for s in SHARED_MAIL_SCOPES[op]):
        return JSONResponse(
            {"ok": False, "error": "shared mailbox permission not granted; the user must reconnect Microsoft 365",
             "code": "shared_not_granted"}, status_code=403)
    # a formatted reply/forward is composed as a draft first (m365_ops._send_composed)
    composed = args.get("format") == "markdown" and (
        op == "mail_forward" or (op == "mail_send" and args.get("reply_to_id")))
    if composed and not ent.m365.has_scope(handle.user_id, "Mail.ReadWrite.Shared" if shared else "Mail.ReadWrite"):
        return JSONResponse(
            {"ok": False, "error": "write permission not granted; the user must reconnect Microsoft 365",
             "code": "shared_not_granted" if shared else "write_not_granted"}, status_code=403)
    try:
        async with ent.http_factory() as http:
            graph = ent.m365.graph_for(http, handle.user_id)
            if op == "sp_read":
                result = await sp_read(graph, args, cfg.max_attachment_mb * 1_048_576)
            elif op == "mail_attachment":
                result = await mail_attachment(graph, args, cfg.max_attachment_mb * 1_048_576)
            elif op in WRITE_OPS:
                result = await WRITE_OPS[op](graph, args)
                log.info("m365: write %s by user %s%s", op, handle.user_id,
                         " (shared mailbox)" if shared else "")  # audit trail, no content
            else:
                result = await READ_OPS[op](graph, args)
    except M365Error as exc:
        return JSONResponse({"ok": False, "error": exc.detail or exc.code, "code": exc.code}, status_code=exc.status)
    except OpError as exc:
        if exc.graph_code or exc.request_id:
            log.info("m365: %s failed: status=%s code=%s request-id=%s", op, exc.status,
                     exc.graph_code or "-", exc.request_id or "-")  # never the body
        error = str(exc)
        if shared and exc.status == 404:
            # first: a wrong `mailbox` for the id is likelier than a missing permission
            error += (" — ids only work in the mailbox they came from: if this id came from an event or a"
                      " search without `mailbox`, call again without `mailbox`")
        if shared and exc.status in (403, 404):
            error += (" — check that this account has Full Access to the shared mailbox"
                      " (sending also needs Send As or Send on Behalf)")
        return JSONResponse({"ok": False, "error": error}, status_code=exc.status)
    except GraphError as exc:
        log.info("m365: graph failure on %s (%s)", op, exc.status)  # never the body
        return JSONResponse({"ok": False, "error": "Microsoft 365 unreachable"}, status_code=502)
    return JSONResponse({"ok": True, **result})
