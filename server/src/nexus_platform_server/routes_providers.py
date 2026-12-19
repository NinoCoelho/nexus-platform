# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/providers — provedores upstream do catálogo de modelos (fase 5 +
v2.1 §7.5, fluxo nexus-like: a chave mora NO cadastro do provedor).

Um provedor agrupa base_url + a auth da chave, em duas camadas:
- `api_key` (payload) — a chave em si, cifrada com o Fernet do gateway
  (security.encrypt_secret, MESMO mecanismo das credenciais de site) e
  gravada em `providers.api_key_enc`. O plaintext só existe no request;
  NENHUMA resposta, log ou erro devolve a chave — o GET devolve apenas
  `has_key: bool`.
- `api_key_env` (legado S1) — o NOME da env var com a chave (pattern
  [A-Z][A-Z0-9_]* rejeita valores colados). Fallback quando o provedor não
  tem chave armazenada. Resolução completa no llm_proxy: api_key_enc >
  api_key_env > sem Authorization (provedor local sem key).

Semântica do `api_key` no POST/PATCH: ausente ou null = não altera;
string vazia "" = REMOVE a chave armazenada; valor = cifra e grava.

`local` marca upstream privado e é o insumo da restrição da estratégia
"local" (llm_proxy: sem provedor local válido ⇒ 503 strategy_unconfigured,
nunca cloud). Modelos com provider_id herdam base_url/auth do provedor NA
RESOLUÇÃO; provedor desabilitado deixa o modelo irresolúvel (404).

POST /admin/providers/{id}/probe-models (v2.1): o gateway chama server-side
`{base_url}/models` (MESMA derivação de URL que /chat/completions do proxy)
com a auth resolvida (key armazenada > env), timeout curto, e devolve os
ids disponíveis — é o insumo do "buscar modelos" da UI. Erros nunca ecoam
a chave.

Delete com modelos referenciando = 409 provider_in_use — desvincule (ou
apague) os modelos primeiro; nada é apagado em cascata.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .auth import Principal
from .db import PlatformStore
from .errors import ApiProblem
from .routes_models import _BASE_URL_PATTERN, _ENV_NAME_PATTERN
from .security import encrypt_secret

admin_router = APIRouter(prefix="/admin")

# Timeout curto do probe (§7.5) — a UI espera o "buscar modelos"; o chat
# usa os timeouts longos do client compartilhado.
_PROBE_TIMEOUT = httpx.Timeout(10.0)


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def _master(request: Request) -> Principal:
    principal = _principal(request)
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


def _store(request: Request) -> PlatformStore:
    return request.app.state.platform.store


# O diálogo manda "" quando o fallback legado está vazio; "" = sem env var
# (no PATCH, limpa). Só o formato não vazio é validado.
_ENV_NAME_OR_EMPTY = r"^([A-Z][A-Z0-9_]*)?$"


# --- payloads -----------------------------------------------------------------


class ProviderPayload(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    base_url: str | None = Field(default=None, pattern=_BASE_URL_PATTERN)
    api_key_env: str | None = Field(default=None, pattern=_ENV_NAME_OR_EMPTY)
    api_key: str | None = Field(default=None, max_length=8000)  # plaintext → cifra
    local: bool = False
    enabled: bool = True


class ProviderPatch(BaseModel):
    """PATCH parcial — campo ausente permanece como está. `api_key` tem
    semântica própria: ausente/null = não altera; "" = remove a chave."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    base_url: str | None = Field(default=None, pattern=_BASE_URL_PATTERN)
    api_key_env: str | None = Field(default=None, pattern=_ENV_NAME_OR_EMPTY)
    api_key: str | None = Field(default=None, max_length=8000)
    local: bool | None = None
    enabled: bool | None = None


# --- helpers -------------------------------------------------------------------


def _provider_view(row: dict[str, Any]) -> dict[str, Any]:
    """Linha do DB → resposta: o ciphertext NUNCA sai (só `has_key`) — o
    plaintext não existe fora do request que o recebeu."""
    view = {k: v for k, v in row.items() if k != "api_key_enc"}
    view["has_key"] = bool(row.get("api_key_enc"))
    return view


def _encrypt_key(request: Request, api_key: str) -> str:
    return encrypt_secret(request.app.state.platform.auth._secret, api_key)


def _norm_base_url(base_url: str | None) -> str | None:
    """Sem "/" final: o proxy e o probe montam f"{base_url}/…" e um
    "https://x/v1/" viraria "//models" (alguns upstreams devolvem 404)."""
    return base_url.rstrip("/") if base_url else base_url


def _apply_api_key(request: Request, provider_id: str, api_key: str | None) -> None:
    """Cifra e grava a chave nova; "" explícito REMOVE a armazenada
    (semântica v2.1: null/ausente = não altera — já tratado no exclude_none)."""
    if api_key is None:
        return
    if api_key == "":
        _store(request).set_provider_api_key(provider_id, None)
        return
    _store(request).set_provider_api_key(provider_id, _encrypt_key(request, api_key))


# --- CRUD -----------------------------------------------------------------------


@admin_router.get("/providers")
def list_providers(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return [_provider_view(row) for row in _store(request).list_providers()]


@admin_router.post("/providers")
def create_provider(payload: ProviderPayload, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_provider_by_name(payload.name) is not None:
        raise ApiProblem(409, "provider already exists", code="provider_exists")
    provider_id = uuid.uuid4().hex
    # Cifra ANTES e grava num INSERT só — nunca existe provedor "sem a key
    # que o admin mandou" entre duas escritas. "" na criação = sem key.
    enc = _encrypt_key(request, payload.api_key) if payload.api_key else None
    store.create_provider(
        provider_id=provider_id,
        name=payload.name,
        base_url=_norm_base_url(payload.base_url),
        api_key_env=payload.api_key_env or None,
        local=payload.local,
        enabled=payload.enabled,
        api_key_enc=enc,
    )
    return _provider_view(store.get_provider(provider_id))  # type: ignore[arg-type]


@admin_router.patch("/providers/{provider_id}")
def patch_provider(
    provider_id: str, payload: ProviderPatch, request: Request
) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_provider(provider_id) is None:
        raise ApiProblem(404, f"no such provider: {provider_id}", code="provider_not_found", params={"id": provider_id})
    patch = payload.model_dump(exclude_none=True)
    new_name = patch.get("name")
    if new_name is not None:
        existing = store.get_provider_by_name(new_name)
        if existing is not None and existing["id"] != provider_id:
            raise ApiProblem(409, "provider already exists", code="provider_exists")
    patch.pop("api_key", None)  # auth vai por set_provider_api_key (cifrada)
    if "base_url" in patch:
        patch["base_url"] = _norm_base_url(patch["base_url"])
    store.update_provider(provider_id, **patch)
    _apply_api_key(request, provider_id, payload.api_key)
    # re-lê DEPOIS da key: o mesmo PATCH pode ter trocado campo e removido a key
    return _provider_view(store.get_provider(provider_id))  # type: ignore[arg-type]


@admin_router.delete("/providers/{provider_id}")
def delete_provider(provider_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_provider(provider_id) is None:
        raise ApiProblem(404, f"no such provider: {provider_id}", code="provider_not_found", params={"id": provider_id})
    if store.provider_in_use(provider_id):
        # Sem cascata: o admin decide o que fazer com os modelos antes.
        return JSONResponse(
            status_code=409,
            content={
                "error": {
                    "code": "provider_in_use",
                    "message": "provider has models referencing it — re-point them to another provider or delete them first",
                }
            },
        )
    store.delete_provider(provider_id)
    return {"deleted": provider_id}


# --- probe de modelos (v2.1 §7.5) -------------------------------------------------
#
# A UI do cadastro de modelos pede "buscar modelos": o gateway chama o
# upstream server-side com a auth resolvida do PROVEDOR (não de um modelo)
# e devolve os ids. Mesma derivação de URL do chat ({base_url}/models — o
# /v1 já vive no base_url, igual a /chat/completions do llm_proxy).


def _probe_error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, **extra}},
    )


def _per_mtok(raw: Any) -> float | None:
    """US$/token (str/num do upstream) → US$/Mtok; inválido/negativo → None
    (OpenRouter usa "-1" em modelos de preço dinâmico)."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        val = float(raw)
    except ValueError:
        return None
    if val < 0 or val != val or val == float("inf"):
        return None
    return round(val * 1_000_000, 6)


@admin_router.post("/providers/{provider_id}/probe-models")
async def probe_models(provider_id: str, request: Request) -> JSONResponse:
    _master(request)
    platform = request.app.state.platform
    provider = platform.store.get_provider(provider_id)
    if provider is None:
        raise ApiProblem(404, f"no such provider: {provider_id}", code="provider_not_found", params={"id": provider_id})
    base_url = str(provider.get("base_url") or "").rstrip("/")  # linhas antigas
    if not base_url:
        raise ApiProblem(422, "provider has no base_url", code="provider_no_base_url")

    from .llm_proxy import _provider_auth

    auth = _provider_auth(platform, provider)
    headers = {"Authorization": f"Bearer {auth}"} if auth else {}
    client: httpx.AsyncClient | None = getattr(platform, "upstream_client", None)
    try:
        if client is not None:
            resp = await client.get(
                f"{base_url}/models", headers=headers, timeout=_PROBE_TIMEOUT
            )
        else:  # fora do app (testes de rota avulsos) — client derinha, fecha já
            async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT) as own:
                resp = await own.get(f"{base_url}/models", headers=headers)
    except Exception:
        # Falha de rede/DNS/timeout — mensagem genérica, NUNCA ecoa a chave
        # nem a URL completa com query (que poderia carregar segredo).
        return _probe_error(502, "provider_unreachable", "provider could not be reached")
    if resp.status_code != 200:
        if resp.status_code in (401, 403):
            message = "invalid key or insufficient permission"
        else:
            message = "upstream returned an error listing models"
        return _probe_error(
            502, "upstream_error", message, upstream_status=resp.status_code
        )
    try:
        data = resp.json()
    except Exception:
        return _probe_error(
            502, "upstream_error", "upstream returned invalid JSON", upstream_status=200
        )
    # OpenAI-compat: {"data": [{"id": ...}, ...]}; tolera lista crua também.
    items = data.get("data") if isinstance(data, dict) else data
    models: list[str] = []
    details: dict[str, dict[str, float]] = {}
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))
                # janela de contexto, quando o upstream informa (OpenRouter:
                # context_length; outros: context_window/max_context_length)
                info: dict[str, float] = {}
                for key in ("context_length", "context_window", "max_context_length"):
                    val = item.get(key)
                    if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                        info["context_length"] = val
                        break
                # preços (OpenRouter: pricing.prompt/completion em US$ POR TOKEN,
                # como string) → US$/Mtok, a unidade do cadastro.
                pricing = item.get("pricing")
                if isinstance(pricing, dict):
                    for src, dst in (("prompt", "input_price"), ("completion", "output_price")):
                        price = _per_mtok(pricing.get(src))
                        if price is not None:
                            info[dst] = price
                if info:
                    details[str(item["id"])] = info
            elif isinstance(item, str):
                models.append(item)
    out: dict[str, Any] = {"models": sorted(set(models))}
    if details:
        out["details"] = details
    return JSONResponse(out)
