# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/auth — bootstrap (first account = master), login, invite acceptance,
logout, me. Short-lived JWT + server-side revocation (invariant no. 10)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from .auth import Principal
from .errors import ApiProblem

router = APIRouter(prefix="/auth")


class Credentials(BaseModel):
    email: str
    password: str


class AcceptPayload(BaseModel):
    token: str
    password: str


def _client_ip(request: Request) -> str:
    # Same source as routes_dashboards/routes_extension. Behind a reverse proxy this is
    # the proxy's address unless uvicorn runs with --proxy-headers/forwarded-allow-ips.
    return request.client.host if request.client else "?"


def _platform(request: Request):
    return request.app.state.platform


@router.get("/status")
def status(request: Request) -> dict[str, Any]:
    store = _platform(request).store
    count = store.count_users()
    return {
        "users": count,
        "bootstrap_open": count == 0,
        "edition": _platform(request).config.edition,
    }


@router.post("/bootstrap")
def bootstrap(payload: Credentials, request: Request) -> dict[str, Any]:
    platform = _platform(request)
    platform.auth.throttle("bootstrap", _client_ip(request))
    user = platform.auth.bootstrap_master(payload.email, payload.password)
    return platform.auth.issue_session(user, request.headers.get("user-agent", ""))


@router.post("/login")
def login(payload: Credentials, request: Request) -> dict[str, Any]:
    return _platform(request).auth.login(
        payload.email, payload.password, request.headers.get("user-agent", ""),
        client_ip=_client_ip(request),
    )


@router.post("/accept")
def accept(payload: AcceptPayload, request: Request) -> dict[str, Any]:
    auth = _platform(request).auth
    auth.throttle("accept", _client_ip(request))
    return auth.accept_invite(
        payload.token, payload.password, request.headers.get("user-agent", "")
    )


@router.post("/reset")
def reset(payload: AcceptPayload, request: Request) -> dict[str, Any]:
    platform = _platform(request)
    platform.auth.throttle("reset", _client_ip(request))
    return platform.auth.reset_password(
        payload.token, payload.password, request.headers.get("user-agent", "")
    )


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


@router.post("/password")
def change_password(payload: PasswordChange, request: Request) -> dict[str, Any]:
    platform = _platform(request)
    principal = platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    revoked = platform.auth.change_password(
        principal.user_id, payload.current_password, payload.new_password,
        principal.session_id,
    )
    return {"ok": True, "revoked": revoked}


@router.post("/logout")
def logout(request: Request) -> dict[str, str]:
    principal: Principal | None = _platform(request).auth.principal_from_bearer(request)
    if principal and principal.session_id:
        _platform(request).store.revoke_session(principal.session_id)
    return {"ok": "true"}


@router.get("/me")
def me(request: Request) -> dict[str, Any]:
    platform = _platform(request)
    principal = platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    user = platform.store.get_user(principal.user_id)
    if not user:
        raise ApiProblem(404, "user not found", code="user_not_found")
    plan = platform.store.get_plan(user["plan_id"])
    quota = platform.quota.snapshot(principal.user_id, plan)
    return {
        "id": user["id"],
        "email": user["email"],
        "role": user["role"],
        "plan": plan["name"] if plan else None,
        "quota": quota,
        # i18n: None = follow the browser language
        "language": user.get("language"),
        "edition": platform.config.edition,
    }


SUPPORTED_UI_LANGUAGES = ("pt", "en", "es")


class MePatch(BaseModel):
    # None (or absent) = follow the browser; any other value must be supported.
    language: str | None = None


@router.patch("/me")
def patch_me(payload: MePatch, request: Request) -> dict[str, Any]:
    platform = _platform(request)
    principal = platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    language = payload.language
    if language is not None and language not in SUPPORTED_UI_LANGUAGES:
        raise ApiProblem(422, "unsupported language", code="language_unsupported")
    if not platform.store.set_user_language(principal.user_id, language):
        raise ApiProblem(404, "user not found", code="user_not_found")
    return {"ok": True, "language": language}
