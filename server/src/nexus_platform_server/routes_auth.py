"""/auth — bootstrap (primeira conta = master), login, aceite de convite,
logout, me. JWT curto + revogação server-side (invariante nº 10)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .auth import Principal

router = APIRouter(prefix="/auth")


class Credentials(BaseModel):
    email: str
    password: str


class AcceptPayload(BaseModel):
    token: str
    password: str


def _platform(request: Request):
    return request.app.state.platform


@router.get("/status")
def status(request: Request) -> dict[str, Any]:
    store = _platform(request).store
    count = store.count_users()
    return {"users": count, "bootstrap_open": count == 0}


@router.post("/bootstrap")
def bootstrap(payload: Credentials, request: Request) -> dict[str, Any]:
    platform = _platform(request)
    if platform.store.count_users() > 0:
        raise HTTPException(status_code=403, detail="bootstrap closed — use invite")
    user = platform.auth.create_user(
        email=payload.email, password=payload.password, role="master", plan_id=None
    )
    return platform.auth._issue_session(user, request.headers.get("user-agent", ""))


@router.post("/login")
def login(payload: Credentials, request: Request) -> dict[str, Any]:
    return _platform(request).auth.login(
        payload.email, payload.password, request.headers.get("user-agent", "")
    )


@router.post("/accept")
def accept(payload: AcceptPayload, request: Request) -> dict[str, Any]:
    return _platform(request).auth.accept_invite(
        payload.token, payload.password, request.headers.get("user-agent", "")
    )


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
        raise HTTPException(status_code=401, detail="unauthorized")
    user = platform.store.get_user(principal.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    plan = platform.store.get_plan(user["plan_id"])
    quota = platform.quota.snapshot(principal.user_id, plan)
    return {
        "id": user["id"],
        "email": user["email"],
        "role": user["role"],
        "plan": plan["name"] if plan else None,
        "quota": quota,
        # i18n: None = seguir o idioma do navegador
        "language": user.get("language"),
    }


SUPPORTED_UI_LANGUAGES = ("pt", "en", "es")


class MePatch(BaseModel):
    # None (ou ausente) = seguir o navegador; qualquer outro valor precisa ser suportado.
    language: str | None = None


@router.patch("/me")
def patch_me(payload: MePatch, request: Request) -> dict[str, Any]:
    platform = _platform(request)
    principal = platform.auth.principal_from_bearer(request)
    if principal is None:
        raise HTTPException(status_code=401, detail="unauthorized")
    language = payload.language
    if language is not None and language not in SUPPORTED_UI_LANGUAGES:
        raise HTTPException(
            status_code=422,
            detail={"reason": "unsupported language", "code": "language_unsupported"},
        )
    if not platform.store.set_user_language(principal.user_id, language):
        raise HTTPException(status_code=404, detail="user not found")
    return {"ok": True, "language": language}
