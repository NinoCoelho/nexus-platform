# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/models + /admin/router + /admin/strategies + /api/models — model
catalog, router and strategies in the DB.

DB × platform.toml policy (see llm_proxy.resolve_model): EMPTY `models`
table ⇒ the proxy mirrors the toml's [[models]]; POPULATED ⇒ the DB is the
source of truth and the toml is ignored. The boot seed (seed_models_from_config)
materializes the toml into the table, so in production the DB is born
populated and the admin edits only through the DB. The seed does NOT create
providers or strategies — those are born empty (strategy without a row =
unconfigured); the boot migration (derive_providers_from_legacy_models,
v2.1 §7.5) gives EVERY model a provider.

Logical name × upstream (v2.1 §7.5): the model name is LOGICAL (what usage
records — stable tracking) and `upstream_model` is the real id at the
provider (what the proxy sends). POST/PATCH REQUIRE provider_id +
upstream_model (422 without) — no new row is born without a provider; the
provider must exist (404) and be enabled (422). base_url/api_key_env LEFT
the payload: the provider owns these values (the legacy fields remain in old
rows and in the table, they just no longer come in through the API). Boot
migration: rows without a provider are grouped by (base_url, api_key_env)
and get a derived provider (name = host of base_url, e.g. "z.ai";
collision → suffix -2, -3), idempotent.

Renaming the logical name: PATCH with `name` swaps the PK WITH CASCADE in a
single transaction (store.rename_model) — model_strategies, router_config and
the {"models": [...]} gates of all groups point to the new name;
usage_events does NOT change (history is a past fact, stays under the old name).
Same reservations as POST: "auto" and the "strategy:" prefix → 409; collision → 409.

`auto` and names starting with "strategy:" are reserved for the router.
Default is UNIQUE: creating/editing with is_default promotes it and unmarks
the previous one; removing or DISABLING the active default fails 409 — promote
another first (the proxy has nowhere to fall back to without an enabled
default). Removing a model clears its references in router_config and in
model_strategies in the same transaction.

Strategies (phase 5): "automatic" is the router config by complexity
(/admin/router — default/complex/fallback heuristic); economy/balanced/
performance/local have a row in model_strategies (model + fallback). The UI
presents the two sources as ONE table (/admin/strategies). Config that
points to a deleted/disabled model shows up as "missing" and the runtime
returns 503 strategy_unconfigured — broken is visible, never silent.

GET /api/models (authenticated as user) returns the minimum for the selector:
{"strategies": [fixed list], "models": [{name, default, default_plan, default_execute}]} of the
ENABLED models visible to the group — no base_url, no env names (the env var
name is internal to the deployment).
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlparse

import httpx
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
    _entry_from_row,
    _upstream,
    _upstream_headers,
    model_allowed,
    model_hidden_from,
    model_catalog,
    policy_preview,
)
from .local_models import LocalModelError, is_managed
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
_ENV_NAME_PATTERN = r"^[A-Z][A-Z0-9_]*$"  # env var NAME — a value (sk-…) does not pass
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
    """Shared validation of the NAIE fields (create and patch)."""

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
    """v2.1 §7.5: provider_id and upstream_model REQUIRED (422 without) — the
    name is LOGICAL and upstream_model is the real id at the provider. base_url/
    api_key_env left the payload: the provider owns these values."""

    name: str = Field(min_length=1, max_length=100)
    provider_id: str = Field(min_length=1)
    upstream_model: str = Field(min_length=1, max_length=200)
    input_price: float = Field(default=0.0, ge=0)
    output_price: float = Field(default=0.0, ge=0)
    is_default: bool = False
    enabled: bool = True
    # context window in tokens (None = unknown) and image support
    context_window: int | None = Field(default=None, ge=1024, le=10_000_000)
    vision: bool = False
    # NAIE phase 1 — declared capabilities (validated in model_caps)
    reasoning_levels: list[str] = Field(default_factory=list)
    quality: dict[str, float] = Field(default_factory=dict)
    deployment: str = ""
    routing_enabled: bool = True
    allow_fallback: bool = True
    cached_input_price: float | None = Field(default=None, ge=0)
    # default model for chat plan mode / execute mode (one of each; marking promotes)
    default_plan: bool = False
    default_execute: bool = False


class ModelPatch(_CapsValidators):
    """Partial PATCH — an absent field stays as it is (provider_id
    null/absent = keeps the current one; the legacy base_url/api_key_env fields
    are no longer accepted here — the provider owns them). A present `name`
    RENAMES the model (PK swap with cascade — see store.rename_model):
    the same PATCH can rename and change other fields."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    provider_id: str | None = Field(default=None, min_length=1)
    upstream_model: str | None = Field(default=None, min_length=1, max_length=200)
    input_price: float | None = Field(default=None, ge=0)
    output_price: float | None = Field(default=None, ge=0)
    is_default: bool | None = None
    enabled: bool | None = None
    # context_window accepts explicit null (clears); absent keeps — see patch_model
    context_window: int | None = Field(default=None, ge=1024, le=10_000_000)
    vision: bool | None = None
    # NAIE phase 1 — absent keeps; cached_input_price accepts null (clears)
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
    """PUT /admin/strategies/{id} (explicit id; "automatic" is /admin/router)."""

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
        # strategy-router namespace — never a real model name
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
    """v2.1 §7.5: the model MUST have a provider. Absent ⇒ 422; nonexistent
    ⇒ 404; existing but DISABLED ⇒ 422 — no row points to a provider
    that is down (the proxy would return 404 on resolution)."""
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
    """Does the model belong to an ENABLED provider with local=1? A legacy row without a
    provider is never local — the restriction is opt-in via the registration."""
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


def _tools_ok(row: dict[str, Any]) -> bool | None:
    value = row.get("tools_ok")
    return None if value is None else bool(value)


def _with_provider_names(
    store: PlatformStore, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Enrich model rows with provider_name (in-memory join — the
    catalog is small and the listing never exposes more than the name)."""
    providers = {str(p["id"]): p for p in store.list_providers()}
    for row in rows:
        provider_id = row.get("provider_id")
        provider = providers.get(str(provider_id)) if provider_id else None
        row["provider_name"] = str(provider["name"]) if provider else None
        # NAIE phase 1: flags as real bool + effective deployment
        row["routing_enabled"] = bool(row.get("routing_enabled", 1))
        row["allow_fallback"] = bool(row.get("allow_fallback", 1))
        row["default_plan"] = bool(row.get("default_plan", 0))
        row["default_execute"] = bool(row.get("default_execute", 0))
        row["tools_ok"] = _tools_ok(row)
        row["deployment_effective"] = deployment_effective(
            row.get("deployment"), bool(provider and provider["local"])
        )
        # window the worker will use: the registered one or the one estimated by the core
        row["context_window_effective"] = effective_context_window(
            SimpleNamespace(
                context_window=int(row.get("context_window") or 0),
                upstream_model=row.get("upstream_model") or row.get("name") or "",
            )
        )
    return rows


# --- boot seed ------------------------------------------------------------------


def seed_models_from_config(config: Any, store: PlatformStore) -> int:
    """Idempotent boot: EMPTY table + toml with entries ⇒ insert
    (enabled=1; is_default from the default flag, falling back to the first entry
    when the toml marks none — same criterion as config.default_model).
    A populated DB is not touched. Returns how many were inserted."""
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


# --- v2.1 boot migration (§7.5): no model without a provider ----------------------


def _provider_name_for_base_url(base_url: str) -> str:
    """Derived provider name = host of base_url (e.g. "z.ai"), without the
    conventional "api." prefix to look presentable in the UI; no usable
    URL ⇒ "local" (a derived provider is never marked local=1 —
    the local strategy restriction is opt-in via the registration)."""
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
    """Name collision (providers.name is UNIQUE) ⇒ suffix -2, -3, …"""
    if store.get_provider_by_name(wanted) is None:
        return wanted
    n = 2
    while store.get_provider_by_name(f"{wanted}-{n}") is not None:
        n += 1
    return f"{wanted}-{n}"


def derive_providers_from_legacy_models(store: PlatformStore) -> int:
    """Idempotent boot (v2.1 §7.5): EVERY model gets a provider. Rows with
    provider_id NULL are grouped by distinct (base_url, api_key_env);
    each group gets ONE derived provider (name = host of base_url,
    collision → -2/-3; inherited api_key_env; enabled=1; local=0) and the rows
    are pointed to it. Reuse: if a provider with the SAME
    base_url+api_key_env already exists (created by a previous boot, or by hand by an admin),
    the rows point to it instead of creating a duplicate — hence running
    again is a no-op. Returns how many rows were repointed."""
    legacy = [row for row in store.list_models() if not row.get("provider_id")]
    if not legacy:
        return 0
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in legacy:
        key = (str(row.get("base_url") or ""), str(row.get("api_key_env") or ""))
        groups.setdefault(key, []).append(row)
    repointed = 0
    for (base_url, api_key_env), rows in groups.items():
        # reuse first (real idempotency: the SAME group never generates a
        # second provider, even if the original derived name collided)
        provider = next(
            (
                p
                for p in store.list_providers()
                if p.get("enabled")  # a disabled one would make the row unresolvable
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
            assert provider is not None  # just created
        for row in rows:
            store.set_model_provider(str(row["name"]), str(provider["id"]))
            repointed += 1
    return repointed


# --- CRUD admin ------------------------------------------------------------------


def _present(store: PlatformStore, name: str) -> dict[str, Any]:
    """Model row already with the API types (bools, parsed JSON,
    deployment_effective) — same shape as the listing."""
    row = _find_model(store, name)
    assert row is not None  # just written
    return _with_provider_names(store, [row])[0]


@admin_router.get("/models")
def list_models(request: Request) -> list[dict[str, Any]]:
    _master(request)
    return _with_provider_names(_store(request), _store(request).list_models())


# Static route: declared BEFORE any /models/{name}.
@admin_router.get("/models/suggest")
async def suggest_models(request: Request, q: str, limit: int = 5) -> dict[str, Any]:
    """Suggests model values from the public catalog (hint only; the searched
    text never leaves the gateway — see model_catalog)."""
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
    if is_managed(payload.provider_id):
        raise ApiProblem(409, "managed by the app: use the local models screen", code="managed_provider")
    if _find_model(store, payload.name) is not None:
        raise ApiProblem(409, "model already exists", code="model_exists")
    if (payload.default_plan or payload.default_execute) and not payload.enabled:
        raise ApiProblem(409, "a disabled model cannot be the plan/execute default", code="default_role_disabled")
    store.upsert_model(
        name=payload.name,
        # base_url/api_key_env no longer come from the payload (v2.1): the owner is the
        # provider. Stored empty — resolution ALWAYS uses the provider.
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


@admin_router.patch("/models/{name:path}")
def patch_model(name: str, payload: ModelPatch, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    row = _find_model(store, name)
    if row is None:
        raise ApiProblem(404, f"no such model: {name}", code="model_not_found",
                         params={"name": name})
    patch = payload.model_dump(exclude_none=True)
    if is_managed(row.get("provider_id")) != is_managed(patch.get("provider_id", row.get("provider_id"))) or (
        is_managed(row.get("provider_id")) and patch.get("upstream_model", row["upstream_model"]) != row["upstream_model"]
    ):
        raise ApiProblem(409, "managed by the app: use the local models screen", code="managed_provider")
    # context_window: EXPLICIT null clears (exclude_none would drop it);
    # absent keeps the current value.
    if "context_window" in payload.model_fields_set and payload.context_window is None:
        patch["context_window"] = None
    # same for cached_input_price: null clears (unknown), never becomes 0
    if (
        "cached_input_price" in payload.model_fields_set
        and payload.cached_input_price is None
    ):
        patch["cached_input_price"] = None
    # Rename of the LOGICAL NAME (v2.1): `name` field in the PATCH — reservations and
    # collision validated BEFORE touching any table (the rename is a PK swap
    # and fails entirely, never halfway).
    role_flags = {r: patch.pop(f"default_{r}") for r in ("plan", "execute") if f"default_{r}" in patch}
    new_name = patch.pop("name", None)
    if new_name is not None and new_name != name:
        _reject_reserved(new_name)
        if _find_model(store, new_name) is not None:
            raise ApiProblem(409, "model already exists", code="model_exists")
    # Validates only the provider SWAP (exists + enabled). Resending the same
    # provider_id (the dialog always sends it) must not block editing a
    # model whose provider was disabled — including to disable it.
    if "provider_id" in patch and patch["provider_id"] != row.get("provider_id"):
        _require_provider(store, patch["provider_id"])
    merged = {**row, **patch}
    if merged["is_default"] and not merged["enabled"]:
        raise ApiProblem(409, "cannot disable the active default — promote another model first",
                         code="default_active")
    if row["is_default"] and not merged["is_default"]:
        # demoting without promoting another leaves the catalog without a default —
        # the proxy has nowhere to fall back to on requests without an explicit model
        others = [
            r
            for r in store.list_models()
            if r["name"] != name and r["enabled"] and r["is_default"]
        ]
        if not others:
            raise ApiProblem(409, "cannot demote the only enabled default — promote another model first",
                             code="default_active")
    if new_name is not None and new_name != name:
        # cascade in one transaction (strategies, router, group gates);
        # the remaining PATCH fields are applied right after, already under the new name
        store.rename_model(name, new_name)
        name = new_name
    store.upsert_model(
        name=name,
        # base_url/api_key_env come from the ROW (legacy) — without a provider these
        # fields still apply in resolution; with a provider they are ignored.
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
        # ALL NAIE fields go in here — the upsert rebuilds the whole row
        # and forgetting a field would silently zero it.
        reasoning_levels=merged.get("reasoning_levels") or [],
        quality=merged.get("quality") or {},
        deployment=str(merged.get("deployment") or ""),
        routing_enabled=bool(merged.get("routing_enabled")),
        allow_fallback=bool(merged.get("allow_fallback")),
        cached_input_price=merged.get("cached_input_price"),
    )
    if any(merged.get(k) != row.get(k) for k in ("upstream_model", "provider_id")):
        store.set_model_tools_ok(name, None)  # another upstream: the old test says nothing
    for role, on in role_flags.items():
        if on and not merged["enabled"]:
            raise ApiProblem(409, "a disabled model cannot be the plan/execute default", code="default_role_disabled")
        store.set_model_role_default(name, role, bool(on))
    return _present(store, name)


# --- tool test --------------------------------------------------------------------
#
# Some OpenAI-compatible endpoints accept `tools` and silently drop them. The agent then
# says it has no terminal or skills, and nothing points at the model. One direct call (no
# strategy, no fallback, not metered in usage) shows it.

_TOOL_TEST_TIMEOUT = httpx.Timeout(connect=10.0, read=90.0, write=30.0, pool=30.0)
_TOOL_TEST_BODY: dict[str, Any] = {
    "messages": [
        {"role": "user", "content": "Call the tool nexus_ping now, with value \"ok\". Do not answer in text."}
    ],
    "tools": [
        {
            "type": "function",
            "function": {
                "name": "nexus_ping",
                "description": "Connection test. Has no effect.",
                "parameters": {
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                    "required": ["value"],
                },
            },
        }
    ],
    "stream": False,
    "max_tokens": 2048,
}


def _called_the_tool(data: Any) -> bool | None:
    """None = inconclusive (cut off before it could answer, or not a chat completion)."""
    try:
        choice = data["choices"][0]
        calls = choice["message"].get("tool_calls") or []
        if any(c["function"]["name"] == "nexus_ping" for c in calls):
            return True
        return None if choice.get("finish_reason") == "length" else False
    except (KeyError, IndexError, TypeError, AttributeError):
        return None


@admin_router.post("/models/{name:path}/test-tools")
async def test_model_tools(name: str, request: Request) -> dict[str, Any]:
    """Does this model really use tools? Stores and returns `tools_ok`; a failed or
    inconclusive call stores nothing."""
    _master(request)
    platform = request.app.state.platform
    row = _find_model(platform.store, name)
    if row is None:
        raise ApiProblem(404, f"no such model: {name}", code="model_not_found",
                         params={"name": name})
    entry = _entry_from_row(platform, row)
    if entry is None:
        raise ApiProblem(422, "provider is disabled", code="provider_disabled",
                         params={"name": str(row.get("provider_id") or "")})
    try:
        base_url, token = await _upstream(platform, entry)
        resp = await platform.upstream_client.post(
            f"{base_url}/chat/completions",
            json={**_TOOL_TEST_BODY, "model": entry.upstream_model},
            headers=_upstream_headers(entry, token),
            timeout=_TOOL_TEST_TIMEOUT,
        )
    except LocalModelError as exc:
        raise ApiProblem(502, exc.message, code=exc.code) from exc
    except httpx.HTTPError as exc:  # never echoes the URL or the key
        raise ApiProblem(502, "provider could not be reached", code="tool_test_unreachable") from exc
    if resp.status_code != 200:
        raise ApiProblem(502, f"upstream returned HTTP {resp.status_code}", code="tool_test_upstream",
                         params={"status": resp.status_code})
    try:
        ok = _called_the_tool(resp.json())
    except ValueError:
        ok = None
    if ok is None:
        raise ApiProblem(502, "the model did not finish the test", code="tool_test_inconclusive")
    platform.store.set_model_tools_ok(name, ok)
    return {"tools_ok": ok}


@admin_router.delete("/models/{name:path}")
def delete_model(name: str, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    row = _find_model(store, name)
    if row is None:
        raise ApiProblem(404, f"no such model: {name}", code="model_not_found",
                         params={"name": name})
    if is_managed(row.get("provider_id")):
        raise ApiProblem(409, "managed by the app: use the local models screen", code="managed_provider")
    if row["is_default"] and row["enabled"]:
        raise ApiProblem(409, "cannot delete the active default — promote another model first",
                         code="default_active")
    store.delete_model(name)  # clears refs in router_config (same transaction)
    return {"deleted": name}


# --- router by complexity ---------------------------------------------------------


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


# --- strategies (phase 5) --------------------------------------------------------
#
# UI unified table: "automatic" (source: router_config — configure via
# /admin/router) + the 4 explicit ones (source: model_strategies). Honest status:
# "configured" only when the row's model exists, is enabled and — for
# local — belongs to a local provider; any breakage shows up as "missing",
# the same criterion the runtime uses to return 503 strategy_unconfigured.
# `mode` (NAIE phase 2) separates pinned × policy (ranking) × no configuration.


def _strategy_view(
    store: PlatformStore, sname: str, plan: Any = None
) -> dict[str, Any]:
    """View of an explicit strategy. `mode`: "pinned" (model pinned and
    usable), "policy" (no model pinned but with at least one eligible
    candidate — the ranking chooses; `preview_model` = winner on a neutral
    general/medium turn) or "unconfigured" (broken row, or policy without a
    candidate; local without a local model). `plan` restricts the preview to the group."""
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
        # BOTH must belong to a local provider — not even cloud as a fallback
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


# --- usage by model × strategy -----------------------------------------------------


@admin_router.get("/usage/models")
def usage_models(request: Request, user_id: str | None = None) -> dict[str, Any]:
    """GROUP BY model, strategy — basis of the phase 5 report. strategy
    '' = direct choice; 'automatic' = router; otherwise the strategy."""
    _master(request)
    return _store(request).usage_by_model_strategy(user_id=user_id)


# --- user selector -----------------------------------------------------------------


@user_router.get("/models")
def list_my_models(request: Request) -> dict[str, Any]:
    """User selector (phase 5): strategies is a FIXED list (the front builds
    the labels and the second level); models = the ENABLED ones visible to the group —
    the selector's minimum. No secrets or upstream details."""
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
            "tools_ok": _tools_ok(row),
        }
        for row in model_catalog(platform)
        if row["enabled"]
        and model_allowed(plan, str(row["name"]))
        and not model_hidden_from(platform, row, principal.user_id, plan)
    ]
    # Strategies without a usable model (not configured, model disabled,
    # local outside a local provider or outside the group gate): the selector
    # disables them instead of letting it fail on send (503 strategy_unconfigured).
    # "automatic" is only unavailable with NO enabled model visible.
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
