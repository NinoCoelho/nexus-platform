"""/admin/models + /admin/router + /admin/strategies + /api/models — catálogo
de modelos, roteador e estratégias no DB.

Política DB × platform.toml (ver llm_proxy.resolve_model): tabela `models`
VAZIA ⇒ o proxy espelha o [[models]] do toml; POPULADA ⇒ o DB é a fonte da
verdade e o toml é ignorado. O seed do boot (seed_models_from_config)
materializa o toml na tabela, então em produção o DB nasce populado e o
admin edita só pelo DB. O seed NÃO cria provedores nem estratégias — esses
nascem vazios (estratégia sem linha = unconfigured).

`api_key_env` é o NOME da env var com a chave — o valor nunca é aceito
(pattern [A-Z][A-Z0-9_]* rejeita chaves coladas) nem exposto em nenhuma
rota. `auto` e nomes começados com "strategy:" são reservados do roteador.
Default é ÚNICO: criar/editar com is_default promove e desmarca o anterior;
remover ou DESATIVAR o default ativo falha 409 — promova outro antes (o
proxy não tem para onde cair sem default habilitado). Remover um modelo
limpa referências dele no router_config e em model_strategies na mesma
transação. Modelos podem referenciar um provedor (provider_id): base_url/
api_key_env do provedor vencem na resolução; o próprio campo do modelo
continua aceito para compatibilidade com linhas legadas sem provedor.

Estratégias (fase 5): "automatic" é a config do roteador por complexidade
(/admin/router — heurística default/complex/fallback); economy/balanced/
performance/local têm linha em model_strategies (modelo + fallback). A UI
apresenta as duas fontes como UMA tabela (/admin/strategies). Config que
aponta para modelo apagado/desabilitado aparece como "missing" e o runtime
devolve 503 strategy_unconfigured — quebrado é visível, nunca silencioso.

GET /api/models (autenticado como usuário) devolve o mínimo para o seletor:
{"strategies": [lista fixa], "models": [{name, default}]} dos modelos
ENABLED visíveis ao grupo — sem base_url, sem env names (o nome da env var
é interno do deployment).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import Principal
from .db import PlatformStore
from .llm_proxy import (
    AUTO_MODEL,
    AUTOMATIC_STRATEGY,
    EXPLICIT_STRATEGIES,
    model_allowed,
    model_catalog,
)

user_router = APIRouter(prefix="/api")
admin_router = APIRouter(prefix="/admin")

_BASE_URL_PATTERN = r"^https?://\S+"
_ENV_NAME_PATTERN = r"^[A-Z][A-Z0-9_]*$"  # NOME de env var — valor (sk-…) não passa
_STRATEGY_ORDER = ("economy", "balanced", "performance", "local")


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


# --- payloads -----------------------------------------------------------------


class ModelPayload(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    base_url: str = Field(pattern=_BASE_URL_PATTERN)
    api_key_env: str = Field(pattern=_ENV_NAME_PATTERN)
    upstream_model: str = Field(min_length=1, max_length=200)
    input_price: float = Field(default=0.0, ge=0)
    output_price: float = Field(default=0.0, ge=0)
    is_default: bool = False
    enabled: bool = True
    provider_id: str | None = None


class ModelPatch(BaseModel):
    """PATCH parcial — campo ausente permanece como está."""

    base_url: str | None = Field(default=None, pattern=_BASE_URL_PATTERN)
    api_key_env: str | None = Field(default=None, pattern=_ENV_NAME_PATTERN)
    upstream_model: str | None = Field(default=None, min_length=1, max_length=200)
    input_price: float | None = Field(default=None, ge=0)
    output_price: float | None = Field(default=None, ge=0)
    is_default: bool | None = None
    enabled: bool | None = None
    provider_id: str | None = None


class RouterPayload(BaseModel):
    default_model: str | None = None
    fallback_model: str | None = None
    complex_enabled: bool = False
    complex_model: str | None = None


class StrategyPayload(BaseModel):
    """PUT /admin/strategies/{id} (id explícito; "automatic" é /admin/router)."""

    model: str = Field(min_length=1, max_length=100)
    fallback: str | None = Field(default=None, min_length=1, max_length=100)


# --- helpers -------------------------------------------------------------------


def _store(request: Request) -> PlatformStore:
    return request.app.state.platform.store


def _find_model(store: PlatformStore, name: str) -> dict[str, Any] | None:
    for row in store.list_models():
        if row["name"] == name:
            return row
    return None


def _reject_reserved(name: str) -> None:
    lowered = name.strip().lower()
    if lowered == AUTO_MODEL:
        raise HTTPException(status_code=409, detail=f"'{AUTO_MODEL}' is a reserved name")
    if lowered.startswith("strategy:"):
        # namespace do roteador de estratégias — nunca é nome de modelo real
        raise HTTPException(
            status_code=409, detail="names starting with 'strategy:' are reserved"
        )


def _require_enabled_model(store: PlatformStore, name: str) -> dict[str, Any]:
    row = _find_model(store, name)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no such model: {name}")
    if not row["enabled"]:
        raise HTTPException(status_code=409, detail=f"model is disabled: {name}")
    return row


def _require_provider(store: PlatformStore, provider_id: str | None) -> None:
    """provider_id opcional, mas quando vem tem que existir (404)."""
    if provider_id and store.get_provider(provider_id) is None:
        raise HTTPException(status_code=404, detail=f"no such provider: {provider_id}")


def _model_is_local(store: PlatformStore, model_row: dict[str, Any]) -> bool:
    """O modelo pertence a provedor HABILITADO com local=1? Linha legada sem
    provedor nunca é local — a restrição é opt-in pelo cadastro."""
    provider_id = model_row.get("provider_id")
    if not provider_id:
        return False
    provider = store.get_provider(str(provider_id))
    return bool(provider and provider["enabled"] and provider["local"])


def _with_provider_names(
    store: PlatformStore, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Enriquece as linhas de modelo com provider_name (join em memória — o
    catálogo é pequeno e a listagem nunca expõe mais que o nome)."""
    names = {str(p["id"]): str(p["name"]) for p in store.list_providers()}
    for row in rows:
        provider_id = row.get("provider_id")
        row["provider_name"] = names.get(str(provider_id)) if provider_id else None
    return rows


# --- seed do boot ---------------------------------------------------------------


def seed_models_from_config(config: Any, store: PlatformStore) -> int:
    """Boot idempotente: tabela VAZIA + toml com entradas ⇒ insere
    (enabled=1; is_default da flag default, com fallback do primeiro entry
    quando o toml não marca nenhum — mesmo critério de config.default_model).
    DB populado não é tocado. Retorna quantos inseriu."""
    if store.list_models():
        return 0
    seeded = 0
    for entry in config.models.values():
        store.upsert_model(
            name=entry.name,
            base_url=entry.base_url,
            api_key_env=entry.api_key_env,
            upstream_model=entry.upstream_model,
            input_price=entry.input_price_per_mtok,
            output_price=entry.output_price_per_mtok,
            is_default=entry.default or entry.name == config.default_model,
            enabled=True,
        )
        seeded += 1
    return seeded


# --- CRUD admin ------------------------------------------------------------------


@admin_router.get("/models")
def list_models(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return _with_provider_names(_store(request), _store(request).list_models())


@admin_router.post("/models")
def create_model(payload: ModelPayload, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    _reject_reserved(payload.name)
    _require_provider(store, payload.provider_id)
    if _find_model(store, payload.name) is not None:
        raise HTTPException(status_code=409, detail="model already exists")
    store.upsert_model(
        name=payload.name,
        base_url=payload.base_url,
        api_key_env=payload.api_key_env,
        upstream_model=payload.upstream_model,
        input_price=payload.input_price,
        output_price=payload.output_price,
        is_default=payload.is_default,
        enabled=payload.enabled,
        provider_id=payload.provider_id,
    )
    return _find_model(store, payload.name)  # type: ignore[return-value]


@admin_router.patch("/models/{name}")
def patch_model(name: str, payload: ModelPatch, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    row = _find_model(store, name)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no such model: {name}")
    patch = payload.model_dump(exclude_none=True)
    _require_provider(store, patch.get("provider_id"))
    merged = {**row, **patch}
    if merged["is_default"] and not merged["enabled"]:
        raise HTTPException(
            status_code=409,
            detail="cannot disable the active default — promote another model first",
        )
    if row["is_default"] and not merged["is_default"]:
        # despromover sem promover outro deixa o catálogo sem default —
        # o proxy não tem para onde cair em pedidos sem model explícito
        others = [
            r
            for r in store.list_models()
            if r["name"] != name and r["enabled"] and r["is_default"]
        ]
        if not others:
            raise HTTPException(
                status_code=409,
                detail="cannot demote the only enabled default — promote another model first",
            )
    store.upsert_model(
        name=name,
        base_url=str(merged["base_url"]),
        api_key_env=str(merged["api_key_env"]),
        upstream_model=str(merged["upstream_model"]),
        input_price=float(merged["input_price"]),
        output_price=float(merged["output_price"]),
        is_default=bool(merged["is_default"]),
        enabled=bool(merged["enabled"]),
        provider_id=merged.get("provider_id"),  # None = linha legada sem provedor
    )
    return _find_model(store, name)  # type: ignore[return-value]


@admin_router.delete("/models/{name}")
def delete_model(name: str, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    row = _find_model(store, name)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no such model: {name}")
    if row["is_default"] and row["enabled"]:
        raise HTTPException(
            status_code=409,
            detail="cannot delete the active default — promote another model first",
        )
    store.delete_model(name)  # limpa refs no router_config (mesma transação)
    return {"deleted": name}


# --- router por complexidade ------------------------------------------------------


def _router_view(cfg: dict[str, Any] | None) -> dict[str, Any]:
    cfg = cfg or {}
    return {
        "default_model": cfg.get("default_model"),
        "fallback_model": cfg.get("fallback_model"),
        "complex_enabled": bool(cfg.get("complex_enabled")),
        "complex_model": cfg.get("complex_model"),
    }


@admin_router.get("/router")
def get_router(request: Request) -> dict[str, Any]:
    _master(request)
    return _router_view(_store(request).get_router_config())


@admin_router.put("/router")
def put_router(payload: RouterPayload, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    for field in ("default_model", "fallback_model", "complex_model"):
        name = getattr(payload, field)
        if name is not None:
            _require_enabled_model(store, name)
    store.set_router_config(
        default_model=payload.default_model,
        fallback_model=payload.fallback_model,
        complex_enabled=payload.complex_enabled,
        complex_model=payload.complex_model,
    )
    return _router_view(store.get_router_config())


# --- estratégias (fase 5) --------------------------------------------------------
#
# Tabela unificada da UI: "automatic" (fonte: router_config — configure via
# /admin/router) + as 4 explícitas (fonte: model_strategies). Status honesto:
# "configured" só quando o modelo da linha existe, está habilitado e — para
# local — pertence a provedor local; qualquer quebra aparece como "missing",
# o mesmo critério que o runtime usa para devolver 503 strategy_unconfigured.


def _strategy_view(store: PlatformStore, sname: str) -> dict[str, Any]:
    row = store.get_strategy(sname)
    model = str(row["model"]) if row and row["model"] else None
    fallback = str(row["fallback"]) if row and row["fallback"] else None
    status = "missing"
    if model:
        model_row = _find_model(store, model)
        if model_row is not None and model_row["enabled"] and (
            sname != "local" or _model_is_local(store, model_row)
        ):
            status = "configured"
    return {"id": sname, "model": model, "fallback": fallback, "status": status}


@admin_router.get("/strategies")
def get_strategies(request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    cfg = store.get_router_config() or {}
    automatic = {
        "id": AUTOMATIC_STRATEGY,
        "model": cfg.get("default_model"),
        "fallback": cfg.get("fallback_model"),
        "complex_enabled": bool(cfg.get("complex_enabled")),
        "complex_model": cfg.get("complex_model"),
        "source": "router_config",
    }
    explicit = [_strategy_view(store, s) for s in _STRATEGY_ORDER]
    return {"strategies": [automatic, *explicit]}


@admin_router.put("/strategies/{strategy_id}")
def put_strategy(
    strategy_id: str, payload: StrategyPayload, request: Request
) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if strategy_id == AUTOMATIC_STRATEGY:
        raise HTTPException(
            status_code=400, detail="automatic is configured via /admin/router"
        )
    if strategy_id not in EXPLICIT_STRATEGIES:
        raise HTTPException(status_code=404, detail=f"unknown strategy: {strategy_id}")
    model_row = _require_enabled_model(store, payload.model)
    fallback_row = (
        _require_enabled_model(store, payload.fallback) if payload.fallback else None
    )
    if strategy_id == "local":
        # os DOIS têm que pertencer a provedor local — cloud nem como fallback
        for row in (model_row, fallback_row):
            if row is not None and not _model_is_local(store, row):
                raise HTTPException(
                    status_code=409,
                    detail=f"model needs a local provider: {row['name']}",
                )
    store.set_strategy(strategy_id, payload.model, payload.fallback)
    return _strategy_view(store, strategy_id)


# --- uso por modelo × estratégia ---------------------------------------------------


@admin_router.get("/usage/models")
def usage_models(request: Request, user_id: str | None = None) -> dict[str, Any]:
    """GROUP BY model, strategy — base do relatório da fase 5. strategy
    '' = escolha direta; 'automatic' = roteador; senão a estratégia."""
    _master(request)
    return _store(request).usage_by_model_strategy(user_id=user_id)


# --- seletor do usuário ------------------------------------------------------------


@user_router.get("/models")
def list_my_models(request: Request) -> dict[str, Any]:
    """Seletor do usuário (fase 5): strategies é lista FIXA (o front monta
    os rótulos e o segundo nível); models = os ENABLED visíveis ao grupo —
    o mínimo do seletor. Nada de segredos ou detalhes de upstream."""
    principal = _principal(request)
    platform = request.app.state.platform
    user = platform.store.get_user(principal.user_id)
    plan = platform.store.get_plan(user["plan_id"]) if user else None
    models = [
        {"name": row["name"], "default": bool(row["is_default"])}
        for row in model_catalog(platform)
        if row["enabled"] and model_allowed(plan, str(row["name"]))
    ]
    return {"strategies": [AUTOMATIC_STRATEGY, *EXPLICIT_STRATEGIES], "models": models}
