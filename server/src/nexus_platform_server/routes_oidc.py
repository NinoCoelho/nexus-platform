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
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from .errors import ApiProblem
from .oidc import OidcError

router = APIRouter(prefix="/auth/oidc")
log = logging.getLogger(__name__)


class ExchangePayload(BaseModel):
    code: str


def _ent(request: Request):
    return request.app.state.platform.enterprise


def _back(code: str = "", error: str = "") -> RedirectResponse:
    target = f"/?oidc_code={quote(code)}" if code else f"/?oidc_error={quote(error)}"
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})


@router.get("/status")
def oidc_status(request: Request) -> dict[str, Any]:
    cfg = _ent(request).oidc_config()
    return {"enabled": cfg.ready, "label": cfg.label}


@router.get("/login")
async def oidc_login(request: Request) -> RedirectResponse:
    try:
        url = await _ent(request).oidc.begin(str(request.base_url))
    except OidcError as exc:
        return _back(error=exc.code)
    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})


@router.get("/callback")
async def oidc_callback(
    request: Request, code: str = "", state: str = "", error: str = ""
) -> RedirectResponse:
    if error or not code or not state:
        return _back(error="idp_denied" if error else "state")
    try:
        handoff = await _ent(request).oidc.complete(
            code, state, request.headers.get("user-agent", "")
        )
    except OidcError as exc:
        log.info("oidc: login refused (%s)", exc.code)  # no claims/secrets in the log
        return _back(error=exc.code)
    return _back(code=handoff)


@router.post("/exchange")
def oidc_exchange(payload: ExchangePayload, request: Request) -> dict[str, Any]:
    try:
        return _ent(request).oidc.exchange(payload.code, request.headers.get("user-agent", ""))
    except OidcError as exc:
        raise ApiProblem(
            exc.status, f"oidc exchange failed: {exc.code}", code="oidc_exchange_failed"
        ) from exc
