"""/admin/providers — provedores upstream do catálogo de modelos (fase 5).

Um provedor agrupa base_url + o NOME da env var com a chave (mesmo padrão
de sempre: a chave em si nunca trafega em config nem no DB — `api_key_env`
passa pelo pattern [A-Z][A-Z0-9_]* que rejeita valores colados). `local`
marca upstream privado e é o insumo da restrição da estratégia "local"
(llm_proxy: sem provedor local válido ⇒ 503 strategy_unconfigured, nunca
cloud). Modelos com provider_id herdam base_url/api_key_env do provedor NA
RESOLUÇÃO; provedor desabilitado deixa o modelo irresolúvel (404).

Delete com modelos referenciando = 409 provider_in_use — desvincule (ou
apague) os modelos primeiro; nada é apagado em cascata.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .auth import Principal
from .db import PlatformStore
from .routes_models import _BASE_URL_PATTERN, _ENV_NAME_PATTERN

admin_router = APIRouter(prefix="/admin")


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise HTTPException(status_code=401, detail="unauthorized")
    return principal


def _master(request: Request) -> Principal:
    principal = _principal(request)
    if principal.role != "master":
        raise HTTPException(status_code=403, detail="master only")
    return principal


def _store(request: Request) -> PlatformStore:
    return request.app.state.platform.store


# --- payloads -----------------------------------------------------------------


class ProviderPayload(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    base_url: str | None = Field(default=None, pattern=_BASE_URL_PATTERN)
    api_key_env: str | None = Field(default=None, pattern=_ENV_NAME_PATTERN)
    local: bool = False
    enabled: bool = True


class ProviderPatch(BaseModel):
    """PATCH parcial — campo ausente permanece como está."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    base_url: str | None = Field(default=None, pattern=_BASE_URL_PATTERN)
    api_key_env: str | None = Field(default=None, pattern=_ENV_NAME_PATTERN)
    local: bool | None = None
    enabled: bool | None = None


# --- CRUD -----------------------------------------------------------------------


@admin_router.get("/providers")
def list_providers(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return _store(request).list_providers()


@admin_router.post("/providers")
def create_provider(payload: ProviderPayload, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_provider_by_name(payload.name) is not None:
        raise HTTPException(status_code=409, detail="provider already exists")
    provider_id = uuid.uuid4().hex
    store.create_provider(
        provider_id=provider_id,
        name=payload.name,
        base_url=payload.base_url,
        api_key_env=payload.api_key_env,
        local=payload.local,
        enabled=payload.enabled,
    )
    return store.get_provider(provider_id)  # type: ignore[return-value]


@admin_router.patch("/providers/{provider_id}")
def patch_provider(
    provider_id: str, payload: ProviderPatch, request: Request
) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_provider(provider_id) is None:
        raise HTTPException(status_code=404, detail=f"no such provider: {provider_id}")
    patch = payload.model_dump(exclude_none=True)
    new_name = patch.get("name")
    if new_name is not None:
        existing = store.get_provider_by_name(new_name)
        if existing is not None and existing["id"] != provider_id:
            raise HTTPException(status_code=409, detail="provider already exists")
    updated = store.update_provider(provider_id, **patch)
    return updated  # type: ignore[return-value]


@admin_router.delete("/providers/{provider_id}")
def delete_provider(provider_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_provider(provider_id) is None:
        raise HTTPException(status_code=404, detail=f"no such provider: {provider_id}")
    if store.provider_in_use(provider_id):
        # Sem cascata: o admin decide o que fazer com os modelos antes.
        return JSONResponse(
            status_code=409,
            content={
                "error": {
                    "code": "provider_in_use",
                    "message": "provider has models referencing it — detach or delete them first",
                }
            },
        )
    store.delete_provider(provider_id)
    return {"deleted": provider_id}
