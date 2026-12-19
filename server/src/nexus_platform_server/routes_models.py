# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/models + /admin/router + /admin/strategies + /api/models — catálogo
de modelos, roteador e estratégias no DB.

Política DB × platform.toml (ver llm_proxy.resolve_model): tabela `models`
VAZIA ⇒ o proxy espelha o [[models]] do toml; POPULADA ⇒ o DB é a fonte da
verdade e o toml é ignorado. O seed do boot (seed_models_from_config)
materializa o toml na tabela, então em produção o DB nasce populado e o
admin edita só pelo DB. O seed NÃO cria provedores nem estratégias — esses
nascem vazios (estratégia sem linha = unconfigured); a migração de boot
(derive_providers_from_legacy_models, v2.1 §7.5) dá provedor a TODO modelo.

Nome lógico × upstream (v2.1 §7.5): o nome do modelo é LÓGICO (o que o
usage registra — tracking estável) e `upstream_model` é o id real no
provedor (o que o proxy envia). POST/PATCH EXIGEM provider_id +
upstream_model (422 sem) — nenhuma linha nova nasce sem provedor; o
provedor tem que existir (404) e estar habilitado (422). base_url/
api_key_env SAÍRAM do payload: quem dono desses valores é o provedor (os
campos legados continuam nas linhas antigas e na tabela, só não entram mais
por API). Migração de boot: linhas sem provedor são agrupadas por
(base_url, api_key_env) e ganham um provedor derivado (nome = host da
base_url, ex. "z.ai"; colisão → sufixo -2, -3), idempotente.

Renome do nome lógico: PATCH com `name` troca a PK COM CASCATA numa única
transação (store.rename_model) — model_strategies, router_config e os gates
{"models": [...]} de todos os grupos passam a apontar para o nome novo;
usage_events NÃO muda (histórico é fato passado, fica no nome antigo).
Mesmas reservas do POST: "auto" e prefixo "strategy:" → 409; colisão → 409.

`auto` e nomes começados com "strategy:" são reservados do roteador.
Default é ÚNICO: criar/editar com is_default promove e desmarca o anterior;
remover ou DESATIVAR o default ativo falha 409 — promova outro antes (o
proxy não tem para onde cair sem default habilitado). Remover um modelo
limpa referências dele no router_config e em model_strategies na mesma
transação.

Estratégias (fase 5): "automatic" é a config do roteador por complexidade
(/admin/router — heurística default/complex/fallback); economy/balanced/
performance/local têm linha em model_strategies (modelo + fallback). A UI
apresenta as duas fontes como UMA tabela (/admin/strategies). Config que
aponta para modelo apagado/desabilitado aparece como "missing" e o runtime
devolve 503 strategy_unconfigured — quebrado é visível, nunca silencioso.

GET /api/models (autenticado como usuário) devolve o mínimo para o seletor:
{"strategies": [lista fixa], "models": [{name, default, default_plan, default_execute}]} dos modelos
ENABLED visíveis ao grupo — sem base_url, sem env names (o nome da env var
é interno do deployment).
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, field_validator

from . import model_catalog as public_catalog
from .auth import Principal
from .db import PlatformStore
from .errors import ApiProblem
from .llm_proxy import (
    AUTO_MODEL,
    AUTOMATIC_STRATEGY,
    EXPLICIT_STRATEGIES,
    model_allowed,
    model_catalog,
    policy_preview,
)
from .model_caps import (
    deployment_effective,
    normalize_deployment,
    normalize_levels,
    normalize_quality,
)
from .spawn_env import effective_context_window

user_router = APIRouter(prefix="/api")
admin_router = APIRouter(prefix="/admin")

_BASE_URL_PATTERN = r"^https?://\S+"
_ENV_NAME_PATTERN = r"^[A-Z][A-Z0-9_]*$"  # NOME de env var — valor (sk-…) não passa
_STRATEGY_ORDER = ("economy", "balanced", "performance", "local")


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


# --- payloads -----------------------------------------------------------------


class _CapsValidators(BaseModel):
    """Validação compartilhada dos campos NAIE (create e patch)."""

    @field_validator("reasoning_levels", check_fields=False)
    @classmethod
    def _levels(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else normalize_levels(value)

    @field_validator("quality", check_fields=False)
    @classmethod
    def _quality(cls, value: dict[str, float] | None) -> dict[str, float] | None:
        return None if value is None else normalize_quality(value)

    @field_validator("deployment", check_fields=False)
    @classmethod
    def _deployment(cls, value: str | None) -> str | None:
        return None if value is None else normalize_deployment(value)


class ModelPayload(_CapsValidators):
    """v2.1 §7.5: provider_id e upstream_model OBRIGATÓRIOS (422 sem) — o
    nome é LÓGICO e o upstream_model é o id real no provedor. base_url/
    api_key_env saíram do payload: dono desses valores é o provedor."""

    name: str = Field(min_length=1, max_length=100)
    provider_id: str = Field(min_length=1)
    upstream_model: str = Field(min_length=1, max_length=200)
    input_price: float = Field(default=0.0, ge=0)
    output_price: float = Field(default=0.0, ge=0)
    is_default: bool = False
    enabled: bool = True
    # janela de contexto em tokens (None = desconhecida) e suporte a imagens
    context_window: int | None = Field(default=None, ge=1024, le=10_000_000)
    vision: bool = False
    # NAIE fase 1 — capacidades declaradas (validadas em model_caps)
    reasoning_levels: list[str] = Field(default_factory=list)
    quality: dict[str, float] = Field(default_factory=dict)
    deployment: str = ""
    routing_enabled: bool = True
    allow_fallback: bool = True
    cached_input_price: float | None = Field(default=None, ge=0)
    # modelo padrão do modo plano / do modo execução do chat (um de cada; marcar promove)
    default_plan: bool = False
    default_execute: bool = False


class ModelPatch(_CapsValidators):
    """PATCH parcial — campo ausente permanece como está (provider_id
    null/ausente = mantém o atual; os campos legados base_url/api_key_env
    não são mais aceitos aqui — dono deles é o provedor). `name` presente
    RENOMEIA o modelo (troca de PK com cascata — ver store.rename_model):
    mesmo PATCH pode renomear e mudar demais campos."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    provider_id: str | None = Field(default=None, min_length=1)
    upstream_model: str | None = Field(default=None, min_length=1, max_length=200)
    input_price: float | None = Field(default=None, ge=0)
    output_price: float | None = Field(default=None, ge=0)
    is_default: bool | None = None
    enabled: bool | None = None
    # context_window aceita null explícito (limpa); ausente mantém — ver patch_model
    context_window: int | None = Field(default=None, ge=1024, le=10_000_000)
    vision: bool | None = None
    # NAIE fase 1 — ausente mantém; cached_input_price aceita null (limpa)
    reasoning_levels: list[str] | None = None
    quality: dict[str, float] | None = None
    deployment: str | None = None
    routing_enabled: bool | None = None
    allow_fallback: bool | None = None
    cached_input_price: float | None = Field(default=None, ge=0)
    default_plan: bool | None = None
    default_execute: bool | None = None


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
        raise ApiProblem(409, f"'{AUTO_MODEL}' is a reserved name", code="name_reserved",
                         params={"name": AUTO_MODEL})
    if lowered.startswith("strategy:"):
        # namespace do roteador de estratégias — nunca é nome de modelo real
        raise ApiProblem(409, "names starting with 'strategy:' are reserved",
                         code="name_reserved_strategy")


def _require_enabled_model(store: PlatformStore, name: str) -> dict[str, Any]:
    row = _find_model(store, name)
    if row is None:
        raise ApiProblem(404, f"no such model: {name}", code="model_not_found",
                         params={"name": name})
    if not row["enabled"]:
        raise ApiProblem(409, f"model is disabled: {name}", code="model_disabled",
                         params={"name": name})
    return row


def _require_provider(store: PlatformStore, provider_id: str | None) -> dict[str, Any]:
    """v2.1 §7.5: o modelo TEM que ter provedor. Ausente ⇒ 422; inexistente
    ⇒ 404; existente mas DESABILITADO ⇒ 422 — nenhuma linha aponta para
    provedor fora do ar (o proxy devolveria 404 na resolução)."""
    if not provider_id:
        raise ApiProblem(422, "provider_id is required", code="provider_required")
    provider = store.get_provider(provider_id)
    if provider is None:
        raise ApiProblem(404, f"no such provider: {provider_id}", code="provider_not_found")
    if not provider["enabled"]:
        raise ApiProblem(422, f"provider is disabled: {provider['name']}",
                         code="provider_disabled", params={"name": provider["name"]})
    return provider


def _model_is_local(store: PlatformStore, model_row: dict[str, Any]) -> bool:
    """O modelo pertence a provedor HABILITADO com local=1? Linha legada sem
    provedor nunca é local — a restrição é opt-in pelo cadastro."""
    provider_id = model_row.get("provider_id")
    if not provider_id:
        return False
    provider = store.get_provider(str(provider_id))
    return bool(
        provider
        and provider["enabled"]
        and deployment_effective(model_row.get("deployment"), bool(provider["local"]))
        == "local"
    )


def _with_provider_names(
    store: PlatformStore, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Enriquece as linhas de modelo com provider_name (join em memória — o
    catálogo é pequeno e a listagem nunca expõe mais que o nome)."""
    providers = {str(p["id"]): p for p in store.list_providers()}
    for row in rows:
        provider_id = row.get("provider_id")
        provider = providers.get(str(provider_id)) if provider_id else None
        row["provider_name"] = str(provider["name"]) if provider else None
        # NAIE fase 1: flags como bool real + implantação efetiva
        row["routing_enabled"] = bool(row.get("routing_enabled", 1))
        row["allow_fallback"] = bool(row.get("allow_fallback", 1))
        row["default_plan"] = bool(row.get("default_plan", 0))
        row["default_execute"] = bool(row.get("default_execute", 0))
        row["deployment_effective"] = deployment_effective(
            row.get("deployment"), bool(provider and provider["local"])
        )
        # janela que o worker vai usar: a cadastrada ou a estimada pelo core
        row["context_window_effective"] = effective_context_window(
            SimpleNamespace(
                context_window=int(row.get("context_window") or 0),
                upstream_model=row.get("upstream_model") or row.get("name") or "",
            )
        )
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
            reasoning_levels=list(entry.reasoning_levels),
            quality=dict(entry.quality),
            deployment=entry.deployment,
            routing_enabled=entry.routing_enabled,
            allow_fallback=entry.allow_fallback,
            cached_input_price=entry.cached_input_price_per_mtok,
        )
        seeded += 1
    return seeded


# --- migração de boot v2.1 (§7.5): nenhum modelo sem provedor ---------------------


def _provider_name_for_base_url(base_url: str) -> str:
    """Nome do provedor derivado = host da base_url (ex. "z.ai"), sem o
    prefixo convencional "api." para ficar apresentável na UI; sem URL
    utilizável ⇒ "local" (provedor derivado nunca é marcado local=1 —
    a restrição da estratégia local é opt-in pelo cadastro)."""
    host = ""
    if base_url:
        try:
            host = urlparse(base_url).hostname or ""
        except ValueError:
            host = ""
    host = host.strip().lower()
    if host.startswith("api."):
        host = host[4:]
    host = host.strip(".")
    return host or "local"


def _unique_provider_name(store: PlatformStore, wanted: str) -> str:
    """Colisão de nome (providers.name é UNIQUE) ⇒ sufixo -2, -3, …"""
    if store.get_provider_by_name(wanted) is None:
        return wanted
    n = 2
    while store.get_provider_by_name(f"{wanted}-{n}") is not None:
        n += 1
    return f"{wanted}-{n}"


def derive_providers_from_legacy_models(store: PlatformStore) -> int:
    """Boot idempotente (v2.1 §7.5): TODO modelo ganha provedor. Linhas com
    provider_id NULL são agrupadas por (base_url, api_key_env) distinto;
    cada grupo ganha UM provedor derivado (nome = host da base_url,
    colisão → -2/-3; api_key_env herdado; enabled=1; local=0) e as linhas
    são apontadas para ele. Reuso: se já existe provedor com o MESMO
    base_url+api_key_env (boot anterior criou, ou admin criou na mão),
    as linhas apontam para ele em vez de criar duplicado — por isso rodar
    de novo é no-op. Retorna quantas linhas foram repontadas."""
    legacy = [row for row in store.list_models() if not row.get("provider_id")]
    if not legacy:
        return 0
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in legacy:
        key = (str(row.get("base_url") or ""), str(row.get("api_key_env") or ""))
        groups.setdefault(key, []).append(row)
    repointed = 0
    for (base_url, api_key_env), rows in groups.items():
        # reuso primeiro (idempotência real: o MESMO grupo nunca gera
        # segundo provedor, mesmo se o nome derivado original colidiu)
        provider = next(
            (
                p
                for p in store.list_providers()
                if p.get("enabled")  # desabilitado tornaria a linha irresolúvel
                and str(p.get("base_url") or "") == base_url
                and str(p.get("api_key_env") or "") == api_key_env
            ),
            None,
        )
        if provider is None:
            name = _unique_provider_name(store, _provider_name_for_base_url(base_url))
            provider_id = uuid.uuid4().hex
            store.create_provider(
                provider_id=provider_id,
                name=name,
                base_url=base_url or None,
                api_key_env=api_key_env or None,
                local=False,
                enabled=True,
            )
            provider = store.get_provider(provider_id)
            assert provider is not None  # acabou de criar
        for row in rows:
            store.set_model_provider(str(row["name"]), str(provider["id"]))
            repointed += 1
    return repointed


# --- CRUD admin ------------------------------------------------------------------


def _present(store: PlatformStore, name: str) -> dict[str, Any]:
    """Linha do modelo já com os tipos da API (bools, JSON parseado,
    deployment_effective) — mesma forma da listagem."""
    row = _find_model(store, name)
    assert row is not None  # acabou de gravar
    return _with_provider_names(store, [row])[0]


@admin_router.get("/models")
def list_models(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return _with_provider_names(_store(request), _store(request).list_models())


# Rota estática: declarada ANTES de qualquer /models/{name}.
@admin_router.get("/models/suggest")
async def suggest_models(request: Request, q: str, limit: int = 5) -> dict[str, Any]:
    """Sugere valores de modelo a partir do catálogo público (só dica; o texto
    buscado nunca sai do gateway — ver model_catalog)."""
    _master(request)
    if not q.strip():
        raise ApiProblem(422, "q must not be blank", code="query_blank")
    config = request.app.state.platform.config
    return await public_catalog.suggest(
        config.data_dir,
        q,
        limit,
        enabled=bool(getattr(config, "catalog_enabled", True)),
        ttl_hours=getattr(config, "catalog_ttl_hours", public_catalog.DEFAULT_TTL_HOURS),
    )


@admin_router.post("/models")
def create_model(payload: ModelPayload, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    _reject_reserved(payload.name)
    _require_provider(store, payload.provider_id)
    if _find_model(store, payload.name) is not None:
        raise ApiProblem(409, "model already exists", code="model_exists")
    if (payload.default_plan or payload.default_execute) and not payload.enabled:
        raise ApiProblem(409, "a disabled model cannot be the plan/execute default", code="default_role_disabled")
    store.upsert_model(
        name=payload.name,
        # base_url/api_key_env não vêm mais do payload (v2.1): o dono é o
        # provedor. Gravados vazios — a resolução SEMPRE usa o provedor.
        base_url="",
        api_key_env="",
        upstream_model=payload.upstream_model,
        input_price=payload.input_price,
        output_price=payload.output_price,
        is_default=payload.is_default,
        enabled=payload.enabled,
        provider_id=payload.provider_id,
        context_window=payload.context_window,
        vision=payload.vision,
        reasoning_levels=payload.reasoning_levels,
        quality=payload.quality,
        deployment=payload.deployment,
        routing_enabled=payload.routing_enabled,
        allow_fallback=payload.allow_fallback,
        cached_input_price=payload.cached_input_price,
    )
    for role in ("plan", "execute"):
        if getattr(payload, f"default_{role}"):
            store.set_model_role_default(payload.name, role, True)
    return _present(store, payload.name)


@admin_router.patch("/models/{name}")
def patch_model(name: str, payload: ModelPatch, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    row = _find_model(store, name)
    if row is None:
        raise ApiProblem(404, f"no such model: {name}", code="model_not_found",
                         params={"name": name})
    patch = payload.model_dump(exclude_none=True)
    # context_window: null EXPLÍCITO limpa (exclude_none o descartaria);
    # ausente mantém o valor atual.
    if "context_window" in payload.model_fields_set and payload.context_window is None:
        patch["context_window"] = None
    # idem cached_input_price: null limpa (desconhecido), nunca vira 0
    if (
        "cached_input_price" in payload.model_fields_set
        and payload.cached_input_price is None
    ):
        patch["cached_input_price"] = None
    # Renome do NOME LÓGICO (v2.1): campo `name` no PATCH — reservas e
    # colisão validadas ANTES de tocar qualquer tabela (o rename é troca de
    # PK e falha inteiro, nunca pela metade).
    role_flags = {r: patch.pop(f"default_{r}") for r in ("plan", "execute") if f"default_{r}" in patch}
    new_name = patch.pop("name", None)
    if new_name is not None and new_name != name:
        _reject_reserved(new_name)
        if _find_model(store, new_name) is not None:
            raise ApiProblem(409, "model already exists", code="model_exists")
    # Valida só a TROCA de provedor (existe + habilitado). Reenviar o mesmo
    # provider_id (o diálogo sempre manda) não pode travar a edição de um
    # modelo cujo provedor foi desabilitado — inclusive para desabilitá-lo.
    if "provider_id" in patch and patch["provider_id"] != row.get("provider_id"):
        _require_provider(store, patch["provider_id"])
    merged = {**row, **patch}
    if merged["is_default"] and not merged["enabled"]:
        raise ApiProblem(409, "cannot disable the active default — promote another model first",
                         code="default_active")
    if row["is_default"] and not merged["is_default"]:
        # despromover sem promover outro deixa o catálogo sem default —
        # o proxy não tem para onde cair em pedidos sem model explícito
        others = [
            r
            for r in store.list_models()
            if r["name"] != name and r["enabled"] and r["is_default"]
        ]
        if not others:
            raise ApiProblem(409, "cannot demote the only enabled default — promote another model first",
                             code="default_active")
    if new_name is not None and new_name != name:
        # cascata numa transação (estratégias, roteador, gates de grupo);
        # os demais campos do PATCH são aplicados logo depois, já no nome novo
        store.rename_model(name, new_name)
        name = new_name
    store.upsert_model(
        name=name,
        # base_url/api_key_env vêm da LINHA (legado) — sem provedor esses
        # campos continuam valendo na resolução; com provedor são ignorados.
        base_url=str(merged.get("base_url") or ""),
        api_key_env=str(merged.get("api_key_env") or ""),
        upstream_model=str(merged["upstream_model"] or merged["name"]),
        input_price=float(merged["input_price"]),
        output_price=float(merged["output_price"]),
        is_default=bool(merged["is_default"]),
        enabled=bool(merged["enabled"]),
        provider_id=merged.get("provider_id"),
        context_window=merged.get("context_window"),
        vision=bool(merged.get("vision")),
        # TODOS os campos NAIE entram aqui — o upsert reconstrói a linha
        # inteira e esquecer um campo o zeraria em silêncio.
        reasoning_levels=merged.get("reasoning_levels") or [],
        quality=merged.get("quality") or {},
        deployment=str(merged.get("deployment") or ""),
        routing_enabled=bool(merged.get("routing_enabled")),
        allow_fallback=bool(merged.get("allow_fallback")),
        cached_input_price=merged.get("cached_input_price"),
    )
    for role, on in role_flags.items():
        if on and not merged["enabled"]:
            raise ApiProblem(409, "a disabled model cannot be the plan/execute default", code="default_role_disabled")
        store.set_model_role_default(name, role, bool(on))
    return _present(store, name)


@admin_router.delete("/models/{name}")
def delete_model(name: str, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    row = _find_model(store, name)
    if row is None:
        raise ApiProblem(404, f"no such model: {name}", code="model_not_found",
                         params={"name": name})
    if row["is_default"] and row["enabled"]:
        raise ApiProblem(409, "cannot delete the active default — promote another model first",
                         code="default_active")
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
# `mode` (NAIE fase 2) separa fixado × policy (ranking) × sem configuração.


def _strategy_view(
    store: PlatformStore, sname: str, plan: Any = None
) -> dict[str, Any]:
    """Visão de uma estratégia explícita. `mode`: "pinned" (modelo fixado e
    utilizável), "policy" (sem modelo fixado mas com ao menos um candidato
    elegível — o ranking escolhe; `preview_model` = vencedor num turno neutro
    general/medium) ou "unconfigured" (linha quebrada, ou policy sem
    candidato; local sem modelo local). `plan` restringe o preview ao grupo."""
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
    view: dict[str, Any] = {
        "id": sname,
        "model": model,
        "fallback": fallback,
        "status": status,
    }
    if model:
        view["mode"] = "pinned" if status == "configured" else "unconfigured"
        return view
    ranked = policy_preview(store, sname, plan)
    if ranked:
        view["mode"] = "policy"
        view["preview_model"] = ranked[0].entry.name
    else:
        view["mode"] = "unconfigured"
    return view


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
        raise ApiProblem(
            400, "automatic is configured via /admin/router", code="strategy_automatic_readonly"
        )
    if strategy_id not in EXPLICIT_STRATEGIES:
        raise ApiProblem(404, f"unknown strategy: {strategy_id}", code="strategy_not_found", params={"id": strategy_id})
    model_row = _require_enabled_model(store, payload.model)
    fallback_row = (
        _require_enabled_model(store, payload.fallback) if payload.fallback else None
    )
    if strategy_id == "local":
        # os DOIS têm que pertencer a provedor local — cloud nem como fallback
        for row in (model_row, fallback_row):
            if row is not None and not _model_is_local(store, row):
                raise ApiProblem(
                    409,
                    f"model needs a local provider: {row['name']}",
                    code="model_needs_local_provider",
                    params={"name": row["name"]},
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
        {
            "name": row["name"],
            "default": bool(row["is_default"]),
            "default_plan": bool(row.get("default_plan", 0)),
            "default_execute": bool(row.get("default_execute", 0)),
        }
        for row in model_catalog(platform)
        if row["enabled"] and model_allowed(plan, str(row["name"]))
    ]
    # Estratégias sem modelo utilizável (não configurada, modelo desabilitado,
    # local fora de provedor local ou fora do gate do grupo): o seletor as
    # desabilita em vez de deixar falhar no send (503 strategy_unconfigured).
    # "automatic" só fica indisponível sem NENHUM modelo habilitado visível.
    unconfigured: list[str] = [] if models else [AUTOMATIC_STRATEGY]
    for sname in EXPLICIT_STRATEGIES:
        view = _strategy_view(platform.store, sname, plan)
        if view["mode"] == "unconfigured" or (
            view["mode"] == "pinned" and not model_allowed(plan, str(view["model"]))
        ):
            unconfigured.append(sname)
    return {
        "strategies": [AUTOMATIC_STRATEGY, *EXPLICIT_STRATEGIES],
        "models": models,
        "unconfigured": unconfigured,
    }
