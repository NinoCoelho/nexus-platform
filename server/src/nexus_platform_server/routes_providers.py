# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/providers — upstream providers of the model catalog (phase 5 +
v2.1 §7.5, nexus-like flow: the key lives IN the provider's record).

A provider groups base_url + the key's auth, in two layers:
- `api_key` (payload) — the key itself, encrypted with the gateway's Fernet
  (security.encrypt_secret, SAME mechanism as site credentials) and
  stored in `providers.api_key_enc`. The plaintext only exists in the request;
  NO response, log or error returns the key — GET returns only
  `has_key: bool`.
- `api_key_env` (legacy S1) — the NAME of the env var holding the key (pattern
  [A-Z][A-Z0-9_]* rejects pasted values). Fallback when the provider has
  no stored key. Full resolution in llm_proxy: api_key_enc >
  api_key_env > no Authorization (local provider without a key).

Semantics of `api_key` on POST/PATCH: absent or null = unchanged;
empty string "" = REMOVES the stored key; value = encrypt and store.

`local` marks a private upstream and is the input for the "local" strategy
restriction (llm_proxy: no valid local provider ⇒ 503 strategy_unconfigured,
never cloud). Models with provider_id inherit base_url/auth from the provider AT
RESOLUTION; a disabled provider makes the model unresolvable (404).

POST /admin/providers/{id}/probe-models (v2.1): the gateway calls server-side
`{base_url}/models` (SAME URL derivation as the proxy's /chat/completions)
with the resolved auth (stored key > env), short timeout, and returns the
available ids — it is the input for the UI's "fetch models". Errors never echo
the key.

`kind = "claude_code"` (creation only, immutable) is the Claude Code CLI of the gateway
host (claude_code/): no URL or key, never `local` (data goes to Anthropic). It runs on the
sign-in of the master who created it: usable by them and by the groups granted each model
(flags {"personal_models": [...]}).

Delete with referencing models = 409 provider_in_use — unlink (or
delete) the models first; nothing is deleted in cascade.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .auth import Principal
from .claude_code import CLAUDE_CODE_BASE_URL, is_reserved_url
from .claude_code import KIND as CLAUDE_CODE_KIND
from .db import PlatformStore
from .errors import ApiProblem, edge_safe
from .local_models import is_managed
from .routes_models import _BASE_URL_PATTERN, _ENV_NAME_PATTERN
from .security import encrypt_secret

admin_router = APIRouter(prefix="/admin")

# Short probe timeout (§7.5) — the UI waits on "fetch models"; chat
# uses the shared client's long timeouts.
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


# The dialog sends "" when the legacy fallback is empty; "" = no env var
# (on PATCH, clears). Only the non-empty format is validated.
_ENV_NAME_OR_EMPTY = r"^([A-Z][A-Z0-9_]*)?$"


# --- payloads -----------------------------------------------------------------


class ProviderPayload(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    base_url: str | None = Field(default=None, pattern=_BASE_URL_PATTERN)
    api_key_env: str | None = Field(default=None, pattern=_ENV_NAME_OR_EMPTY)
    api_key: str | None = Field(default=None, max_length=8000)  # plaintext → cifra
    local: bool = False
    enabled: bool = True
    kind: Literal["openai_compat", "claude_code"] = "openai_compat"


class ProviderPatch(BaseModel):
    """Partial PATCH — an absent field stays as is. `api_key` has
    its own semantics: absent/null = unchanged; "" = removes the key."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    base_url: str | None = Field(default=None, pattern=_BASE_URL_PATTERN)
    api_key_env: str | None = Field(default=None, pattern=_ENV_NAME_OR_EMPTY)
    api_key: str | None = Field(default=None, max_length=8000)
    local: bool | None = None
    enabled: bool | None = None


# --- helpers -------------------------------------------------------------------


def _provider_view(row: dict[str, Any]) -> dict[str, Any]:
    """DB row → response: the ciphertext NEVER leaves (only `has_key`) — the
    plaintext does not exist outside the request that received it."""
    view = {k: v for k, v in row.items() if k != "api_key_enc"}
    view["has_key"] = bool(row.get("api_key_enc"))
    return view


def _encrypt_key(request: Request, api_key: str) -> str:
    return encrypt_secret(request.app.state.platform.auth._secret, api_key)


def _norm_base_url(base_url: str | None) -> str | None:
    """No trailing "/": the proxy and the probe build f"{base_url}/…" and a
    "https://x/v1/" would become "//models" (some upstreams return 404)."""
    return base_url.rstrip("/") if base_url else base_url


def _reject_reserved_url(base_url: str | None) -> None:
    """The internal host is only reachable through kind=claude_code, which has an owner."""
    if is_reserved_url(base_url):
        raise ApiProblem(422, "this base_url is reserved", code="provider_url_reserved")


def _apply_api_key(request: Request, provider_id: str, api_key: str | None) -> None:
    """Encrypts and stores the new key; explicit "" REMOVES the stored one
    (v2.1 semantics: null/absent = unchanged — already handled in exclude_none)."""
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


@admin_router.get("/providers/claude-code/status")
async def claude_code_status(request: Request) -> dict[str, Any]:
    """Is the CLI installed and signed in on the gateway host? No account data."""
    _master(request)
    return await request.app.state.platform.claude_code.executor.status()


@admin_router.post("/providers")
def create_provider(payload: ProviderPayload, request: Request) -> dict[str, Any]:
    principal = _master(request)
    _reject_reserved_url(payload.base_url)
    store = _store(request)
    if store.get_provider_by_name(payload.name) is not None:
        raise ApiProblem(409, "provider already exists", code="provider_exists")
    provider_id = uuid.uuid4().hex
    if payload.kind == CLAUDE_CODE_KIND:
        store.create_provider(
            provider_id=provider_id,
            name=payload.name,
            base_url=CLAUDE_CODE_BASE_URL,
            api_key_env=None,
            local=False,
            enabled=payload.enabled,
            kind=CLAUDE_CODE_KIND,
            owner_user_id=principal.user_id,
        )
        return _provider_view(store.get_provider(provider_id))  # type: ignore[arg-type]
    # Encrypt BEFORE and store in a single INSERT — a provider "without the key
    # the admin sent" never exists between two writes. "" on creation = no key.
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
    _reject_reserved_url(payload.base_url)
    store = _store(request)
    current = store.get_provider(provider_id)
    if current is None:
        raise ApiProblem(404, f"no such provider: {provider_id}", code="provider_not_found", params={"id": provider_id})
    if is_managed(provider_id):
        raise ApiProblem(409, "managed by the app: use the local models screen", code="managed_provider")
    patch = payload.model_dump(exclude_none=True)
    personal = current.get("kind") == CLAUDE_CODE_KIND
    if personal:  # only the name and the on/off switch mean anything here
        patch = {k: v for k, v in patch.items() if k in ("name", "enabled")}
    new_name = patch.get("name")
    if new_name is not None:
        existing = store.get_provider_by_name(new_name)
        if existing is not None and existing["id"] != provider_id:
            raise ApiProblem(409, "provider already exists", code="provider_exists")
    patch.pop("api_key", None)  # auth goes via set_provider_api_key (encrypted)
    if "base_url" in patch:
        patch["base_url"] = _norm_base_url(patch["base_url"])
    store.update_provider(provider_id, **patch)
    if not personal:
        _apply_api_key(request, provider_id, payload.api_key)
    # re-reads AFTER the key: the same PATCH may have changed a field and removed the key
    return _provider_view(store.get_provider(provider_id))  # type: ignore[arg-type]


@admin_router.delete("/providers/{provider_id}")
def delete_provider(provider_id: str, request: Request) -> dict[str, Any]:
    _master(request)
    store = _store(request)
    if store.get_provider(provider_id) is None:
        raise ApiProblem(404, f"no such provider: {provider_id}", code="provider_not_found", params={"id": provider_id})
    if is_managed(provider_id):
        raise ApiProblem(409, "managed by the app: use the local models screen", code="managed_provider")
    if store.provider_in_use(provider_id):
        # No cascade: the admin decides what to do with the models first.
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


# --- model probe (v2.1 §7.5) -------------------------------------------------
#
# The model registry UI asks for "fetch models": the gateway calls the
# upstream server-side with the PROVIDER's resolved auth (not a model's)
# and returns the ids. Same URL derivation as chat ({base_url}/models — the
# /v1 already lives in base_url, same as llm_proxy's /chat/completions).


def _probe_error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        status_code=edge_safe(status),
        content={"error": {"code": code, "message": message, **extra}},
    )


def _per_mtok(raw: Any) -> float | None:
    """US$/token (upstream str/num) → US$/Mtok; invalid/negative → None
    (OpenRouter uses "-1" on dynamic-price models)."""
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
        else:  # outside the app (standalone route tests) — loose client, close now
            async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT) as own:
                resp = await own.get(f"{base_url}/models", headers=headers)
    except Exception:
        # Network/DNS/timeout failure — generic message, NEVER echoes the key
        # nor the full URL with query (which could carry a secret).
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
    # OpenAI-compat: {"data": [{"id": ...}, ...]}; also tolerates a raw list.
    items = data.get("data") if isinstance(data, dict) else data
    models: list[str] = []
    details: dict[str, dict[str, float]] = {}
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))
                # context window, when the upstream reports it (OpenRouter:
                # context_length; others: context_window/max_context_length)
                info: dict[str, float] = {}
                for key in ("context_length", "context_window", "max_context_length"):
                    val = item.get(key)
                    if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                        info["context_length"] = val
                        break
                # prices (OpenRouter: pricing.prompt/completion in US$ PER TOKEN,
                # as a string) → US$/Mtok, the registration unit.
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
