# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/auth/oidc — "Sign in with Microsoft" login (Authorization Code + PKCE).

Public by nature (the browser has no session yet). The platform JWT
NEVER goes in a URL: the callback redirects with a single-use code (60 s) that
the SPA exchanges at POST /auth/oidc/exchange.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from .errors import ApiProblem
from .oidc import OidcError

router = APIRouter(prefix="/auth/oidc")
log = logging.getLogger(__name__)


class ExchangePayload(BaseModel):
    code: str


class MobileExchangePayload(BaseModel):
    code: str
    name: str | None = None
    client_version: str | None = None

MOBILE_SCHEME = "nexusplatform-mobile"


def _ent(request: Request):
    return request.app.state.platform.enterprise


def _back(code: str = "", error: str = "", mobile: bool = False) -> RedirectResponse:
    if mobile:  # the iOS app's ASWebAuthenticationSession intercepts this scheme
        q = f"code={quote(code)}" if code else f"error={quote(error)}"
        return RedirectResponse(
            f"{MOBILE_SCHEME}://oidc?{q}", status_code=302, headers={"Cache-Control": "no-store"}
        )
    target = f"/?oidc_code={quote(code)}" if code else f"/?oidc_error={quote(error)}"
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})


@router.get("/status")
def oidc_status(request: Request) -> dict[str, Any]:
    cfg = _ent(request).oidc_config()
    return {"enabled": cfg.ready, "label": cfg.label}


@router.get("/login")
async def oidc_login(request: Request, client: str = "") -> RedirectResponse:
    mobile = client == "ios"
    try:
        url = await _ent(request).oidc.begin(str(request.base_url), "ios" if mobile else "")
    except OidcError as exc:
        return _back(error=exc.code, mobile=mobile)
    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})


@router.get("/callback")
async def oidc_callback(
    request: Request, code: str = "", state: str = "", error: str = ""
) -> RedirectResponse:
    if state and _ent(request).estore.peek_state_client(state) == "reauth":
        return await _reauth_callback(request, code, state, error)
    # read (not consume) the state first: it says whether to return to the web or to the app
    mobile = bool(state) and _ent(request).estore.peek_state_client(state) == "ios"
    if error or not code or not state:
        return _back(error="idp_denied" if error else "state", mobile=mobile)
    try:
        handoff = await _ent(request).oidc.complete(
            code, state, request.headers.get("user-agent", "")
        )
    except OidcError as exc:
        log.info("oidc: login refused (%s)", exc.code)  # no claims/secrets in the log
        return _back(error=exc.code, mobile=mobile)
    return _back(code=handoff, mobile=mobile)


async def _reauth_callback(request: Request, code: str, state: str, error: str) -> HTMLResponse:
    """Popup opened by the device pairing dialog: records the outcome, never issues a session."""
    from .routes_extension import flow_by_state

    flow = flow_by_state(state)
    failure = "reauth_required"
    if flow is not None and code and not error:
        try:
            await _ent(request).oidc.confirm_identity(code, state, flow.user_id, flow.started)
            flow.done, failure = True, ""
        except OidcError as exc:
            log.info("oidc: reauth refused (%s)", exc.code)
            failure = exc.code if exc.code.startswith("reauth_") else failure
    if flow is not None:
        flow.error = failure
    pt = request.headers.get("accept-language", "").lower().startswith("pt")
    if failure:
        text = "Não foi possível confirmar. Feche esta janela e veja o aviso no Nexus." if pt else (
            "Could not confirm. Close this window and check the message in Nexus.")
    else:
        text = "Identidade confirmada. Pode fechar esta janela." if pt else (
            "Identity confirmed. You can close this window.")
    return HTMLResponse(
        f'<!doctype html><meta charset="utf-8"><title>Nexus</title>'
        f'<p style="font:16px system-ui;margin:3em;text-align:center">{text}</p>'
        "<script>window.close()</script>",
        headers={"Cache-Control": "no-store"},
    )


@router.post("/exchange")
def oidc_exchange(payload: ExchangePayload, request: Request) -> dict[str, Any]:
    try:
        return _ent(request).oidc.exchange(payload.code, request.headers.get("user-agent", ""))
    except OidcError as exc:
        raise ApiProblem(
            exc.status, f"oidc exchange failed: {exc.code}", code="oidc_exchange_failed"
        ) from exc


@router.post("/mobile-exchange")
def oidc_mobile_exchange(payload: MobileExchangePayload, request: Request) -> dict[str, Any]:
    """Handoff code → device token + short-lived JWT (same reply as /mobile/pair)."""
    from . import routes_extension as ext
    from .routes_mobile import issue_device

    ext._check_pair_rate(request)
    try:
        user, _ = _ent(request).oidc.consume_user(payload.code)
    except OidcError as exc:
        raise ApiProblem(
            exc.status, f"oidc exchange failed: {exc.code}", code="oidc_exchange_failed"
        ) from exc
    return issue_device(request, user, payload.name, payload.client_version)
