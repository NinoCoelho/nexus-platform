# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/internal/llm — the gateway's LLM proxy (invariants #2 and #11).

Workers NEVER see keys: they call this proxy with the ephemeral instance
token; the gateway injects the upstream key (v2.1 §7.5: the provider's
api_key_enc decrypted in memory > legacy env name > no Authorization for a
local provider without a key), sends the registered upstream_model, and
measures and reconciles the quota. Overrun = 402 quota_exceeded — NEVER 429.

Model resolution (DB × platform.toml policy — decisive, single):
- EMPTY `models` table ⇒ mirrors [[models]] from platform.toml (pre-DB
  behavior; covers databases created before the DB catalog).
- POPULATED DB ⇒ the DB is the source of truth; the toml is IGNORED — even a
  name that only exists in the toml resolves as unknown_model (404). The boot
  seed (routes_models.seed_models_from_config) materializes the toml into the
  table, so in production the DB is born populated.

Complexity router: with router_config.complex_enabled, requests WITHOUT an
explicit model (or with "auto") go through a deterministic local heuristic
over the messages (route_is_complex — no LLM call) and go to
complex_model or default_model. A real explicit model is never re-routed.

Strategies (phase 5, plan §7.2) — the request's model may be "strategy:<id>":
- automatic: the usual complexity heuristic (router_config); also covers
  "auto" and a missing model. Label in usage: "automatic". Without the
  complex router on (and with a DB catalog), the turn is classified
  (classifier.py — heuristic by default, optional ONNX; always falls back to
  policies.classify_turn) and the tier picks the policy: simple→economy,
  medium→balanced, complex/advanced→performance; with no eligible model, it
  falls back to legacy.
- economy/balanced/performance: model (+ fallback) fixed by the
  model_strategies row — admin's choice, NO heuristic. WITHOUT a pinned model
  (NAIE phase 2) the policy ranks the catalog (policies.rank): the winner is
  the model and the next eligible one is the fallback; no eligible ⇒ 503
  strategy_unconfigured. "strategy:local_only" is an alias of "strategy:local".
- local: model and fallback must belong to a provider with local=1 (without
  a row, the ranking only considers local models); without a
  valid config ⇒ 503 strategy_unconfigured — NEVER re-routes to cloud
  (privacy constraint, not a preference). The normal flow's fallback
  (router_config) does not apply: its fallback is also local, or there is no retry.
- explicit real name: the usual strict truth (404 if unknown);
  empty strategy label.
Broken config (strategy model deleted/disabled, provider no longer
local) ⇒ 503 strategy_unconfigured — visible on purpose,
never silently degrades to the default. "strategy:<unknown>" is
404 unknown_model. The group gate (flags_json.models) applies to the model and
fallback resolved by ANY path.

Attempt ladder (NAIE 3.2, escalation.plan_attempts): primary → ONE retry
on the same model → fallback → escalation (only on automatic choice: best
`performance` candidate not yet tried, one reasoning level up). Only advances on transport failure,
5xx, 429 or a quota/credit failure (402, or a 400/403/429 whose body says so —
escalation.retry_class; it skips the same-model retry and any attempt on the same provider) —
any other 4xx goes back to the client. With [routing] ttft_timeout_s > 0 a streaming attempt
with no first body byte in time is abandoned (never retried on the same model); all stalled ⇒
504 upstream_timeout. Cap in [routing] max_total_attempts
(default 4); under the local strategy every attempt is local (fail-closed). The SAME
quota reservation serves all of them — the reconcile uses the prices of whoever served.
Streaming: a new attempt only happens while nothing has reached the client (initial send /
status); after the first chunk there is no retry — an error mid-stream releases
the reservation as before. Response: X-Nexus-Attempts and X-Nexus-Route-Source.

Audit (NAIE 4): one row in routing_decisions per request that reached the ladder
(written at the END — outcome, attempts, latency and real cost from settle; in
streaming, after the stream; client_abort if the client gave up). Routing
metadata only. A failure to write becomes a warning. Success responses carry
X-Nexus-Model and X-Nexus-Upstream-Model. [routing] shadow = true: where the
policies fill gaps (auto without router_config; strategy without a pinned
model, except local) it serves the LEGACY selection and only records what the policy
would have chosen (shadow_model/shadow_policy); with no usable legacy, the policy wins.

Session affinity (NAIE 3.1): with X-Nexus-Session-Id, the AUTOMATIC choice
(auto/missing/policy without a pinned model) is stored in session_routing_state and
reused (tool loop always; a new message only moves up a tier).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, AsyncIterator, NamedTuple

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .capabilities import plan_flags
from .claude_code import KIND as CLAUDE_CODE_KIND
from .config import ModelEntry
from .cost_estimator import (
    IMAGE_PART_TYPES,
    IMAGE_TOKENS,
    TurnEstimate,
    estimate_input_tokens,
    estimate_output_tokens,
    is_image_part,
    reasoning_allowance,
)
from .escalation import (
    DEFAULT_MAX_TOTAL,
    PRIMARY,
    TTFT,
    TRANSIENT,
    Attempt,
    plan_attempts,
    retriable_failure,
    retry_class,
    should_skip,
)
from .local_models import LocalModelError, is_managed
from .model_caps import REASONING_LEVELS, deployment_effective, load_levels, load_quality
from .classifier import (
    ClassifierResult,
    HEURISTIC_VERSION,
    effective_classifier_cfg,
    get_runtime,
    select_text,
)
from .policies import (
    COMPLEX_HINTS,
    CODE_DECL_RE,
    CODE_PATH_RE,
    LONG_PROMPT_CHARS,
    TIERS,
    Candidate,
    TurnSignal,
    without_system,
    normalize_policy,
    policy_for_tier,
    rank,
    survivors,
)
from .reasoning import Resolution, parse_reasoning, resolve_reasoning
from .quota import QuotaDecision
from .llm_proxy_accounting import (
    COST_HEADER,  # noqa: F401  (re-export)
    MODEL_HEADER,  # noqa: F401  (re-export)
    UPSTREAM_MODEL_HEADER,  # noqa: F401  (re-export)
    PrefetchedStream as _PrefetchedStream,  # noqa: F401  (re-export)
    TurnAccounting,
    actual_cost as _actual_cost,  # noqa: F401  (re-export)
    candidates_json as _candidates_json,
    drain as _drain,
    last_stream_usage,
)
from .security import decrypt_secret

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/llm")

_DROP_REQ_HEADERS = {"authorization", "host", "content-length", "connection", "cookie"}

# Model whose name means "let the gateway choose" — reserved for the
# router; the /admin/models CRUD rejects it.
AUTO_MODEL = "auto"

# Response: EFFECTIVE reasoning level of the winning attempt (NAIE)
REASONING_HEADER = "X-Nexus-Reasoning-Effective"
# Response: estimated cost (USD, 6 decimals) of the model that served — informational
# Response: origin of the model choice — affinity|classified|pinned|explicit
ROUTE_SOURCE_HEADER = "X-Nexus-Route-Source"
# Response: how many upstream attempts the request consumed (ladder 3.2)
ATTEMPTS_HEADER = "X-Nexus-Attempts"
# Responses: LOGICAL model that served and the real id at the provider (NAIE 4 audit)
# Turn classification (UI-friendly; never exposes the model).
TIER_HEADER = "X-Nexus-Tier"
DOMAIN_HEADER = "X-Nexus-Domain"
# Audit trail: caps on candidates_json (metadata only, bounded size)
# Session affinity: consecutive failures of the stored model that discard it
AFFINITY_FAIL_RESET = 2

# Strategies (phase 5): the model travels as "strategy:<id>" and the gateway
# resolves it. "automatic" is the usual router (router_config); the explicit ones
# have their own row in model_strategies.
STRATEGY_PREFIX = "strategy:"
AUTOMATIC_STRATEGY = "automatic"
EXPLICIT_STRATEGIES = ("economy", "balanced", "performance", "local")

# Router heuristic: the signals (code, analysis, long prompt) live in
# policies.py and are shared with the tier classifier.
_COMPLEX_HINTS = COMPLEX_HINTS
_CODE_DECL_RE = CODE_DECL_RE
_CODE_PATH_RE = CODE_PATH_RE
_LONG_PROMPT_CHARS = LONG_PROMPT_CHARS


def _err(status: int, message: str, code: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code, **extra}},
        status_code=status,
    )


def _instance_handle(request: Request):
    """Authenticates the ephemeral instance token. The X-User-Id header alone does NOT
    authenticate anything — metering must not be attributable to the wrong user.
    Returns (handle, error) — error is a ready JSONResponse or None."""
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    supervisor = request.app.state.platform.supervisor
    handle = supervisor.get_by_token(token) if token else None
    if handle is None:
        return None, _err(401, "invalid or missing worker instance token", "unauthorized")
    # A disabled/offboarded account must not spend quota or reach providers even if its
    # worker is still alive (e.g. the read-only handover worker of an offboarded user).
    user = request.app.state.platform.store.get_user(handle.user_id)
    if user is None or user["status"] != "active":
        return None, _err(403, "account is not active", "account_inactive")
    return handle, None


# --- catalog: DB → toml resolution ------------------------------------------


def _entry_from_row(platform: Any, row: dict[str, Any]) -> ModelEntry | None:
    """DB row → ModelEntry. With provider_id, base_url/api_key_env come
    from the provider (they win over the row's own, which stay as a fallback for
    legacy config); missing or disabled provider ⇒ None — the model
    does not resolve (404 on the proxy), never goes out with incomplete config."""
    base_url = row["base_url"]
    api_key_env = row["api_key_env"]
    personal = False
    owner = ""
    provider_id = row.get("provider_id")
    if provider_id:
        provider = platform.store.get_provider(str(provider_id))
        if provider is None or not provider["enabled"]:
            return None
        base_url = provider["base_url"]
        api_key_env = provider["api_key_env"]
        # Claude Code runs on one person's sign-in: never picked automatically nor used as a
        # fallback, whatever the row says; only the owner and the groups it was granted to use it.
        personal = provider.get("kind") == CLAUDE_CODE_KIND
        owner = str(provider.get("owner_user_id") or "?") if personal else ""
    return ModelEntry(
        name=str(row["name"]),
        base_url=str(base_url or ""),
        api_key_env=str(api_key_env or ""),
        upstream_model=str(row["upstream_model"] or row["name"]),
        input_price_per_mtok=float(row["input_price"] or 0),
        output_price_per_mtok=float(row["output_price"] or 0),
        default=bool(row["is_default"]),
        provider_id=str(provider_id or ""),
        vision=bool(row.get("vision")),
        context_window=int(row.get("context_window") or 0),
        reasoning_levels=tuple(load_levels(row.get("reasoning_levels"))),
        quality=load_quality(row.get("quality")),
        deployment=str(row.get("deployment") or ""),
        routing_enabled=bool(row.get("routing_enabled", 1)) and not personal,
        allow_fallback=bool(row.get("allow_fallback", 1)) and not personal,
        cached_input_price_per_mtok=(
            float(row["cached_input_price"])
            if row.get("cached_input_price") is not None
            else None
        ),
        owner_user_id=owner,
    )


def _personal_grants(plan: dict[str, Any] | None) -> set[str]:
    """flags_json {"personal_models": [...]}: personal-provider models opened to the group."""
    granted = plan_flags(plan).get("personal_models")
    return {str(m) for m in granted} if isinstance(granted, list) else set()


def _personal_denied(entry: ModelEntry, user_id: str, plan: dict[str, Any] | None) -> bool:
    """Somebody else's personal model, not granted to this group."""
    owner = entry.owner_user_id
    return bool(owner) and owner != user_id and entry.name not in _personal_grants(plan)


def model_hidden_from(
    platform: Any, row: dict[str, Any], user_id: str, plan: dict[str, Any] | None
) -> bool:
    """Is the catalog row a personal model this user may not use?"""
    entry = _entry_from_row(platform, row) if row.get("provider_id") else None
    return entry is not None and _personal_denied(entry, user_id, plan)


def _toml_catalog(config: Any) -> list[dict[str, Any]]:
    """Row-like mirror of the toml [[models]] (empty DB)."""
    return [
        {
            "name": e.name,
            "base_url": e.base_url,
            "api_key_env": e.api_key_env,
            "upstream_model": e.upstream_model,
            "input_price": e.input_price_per_mtok,
            "output_price": e.output_price_per_mtok,
            "is_default": e.default,
            "enabled": True,
            "reasoning_levels": list(e.reasoning_levels),
            "quality": dict(e.quality),
            "deployment": e.deployment,
            "routing_enabled": 1 if e.routing_enabled else 0,
            "allow_fallback": 1 if e.allow_fallback else 0,
            "cached_input_price": e.cached_input_price_per_mtok,
        }
        for e in config.models.values()
    ]


def model_catalog(platform: Any) -> list[dict[str, Any]]:
    """Same policy as resolve_model, in list form: populated DB ⇒
    DB rows; empty ⇒ toml mirror. Consumed by the user selector
    (/api/models) so it never diverges from what the proxy actually resolves."""
    rows = platform.store.list_models()
    if rows:
        return rows
    return _toml_catalog(platform.config)


def resolve_model(platform: Any, name: Any) -> ModelEntry | None:
    """Name → ModelEntry. None/""/AUTO resolves to the enabled default.
    A populated DB is the truth (toml ignored) and STRICT: unknown or
    disabled name → None (404 on the proxy) — never silently re-routes an
    explicit request to the default (the worker notices the rename). The
    toml mirror, however, preserves the LEGACY SEMANTICS of config.model (unknown →
    default), so non-seeded deployments do not change behavior."""
    rows = platform.store.list_models()
    if not rows:  # empty DB ⇒ mirror the toml (config.model already handles default)
        return platform.config.model(name if isinstance(name, str) else None)
    enabled = [r for r in rows if r["enabled"]]
    if not isinstance(name, str) or not name or name == AUTO_MODEL:
        for row in enabled:
            if row["is_default"]:
                return _entry_from_row(platform, row)
        return None
    for row in enabled:
        if row["name"] == name:
            return _entry_from_row(platform, row)
    return None


def model_allowed(plan: dict[str, Any] | None, model_name: str) -> bool:
    """Group gate: flags_json {"models": [...]} restricts the catalog —
    missing/empty list = all allowed. A personal model granted to the group
    passes too. Function shared by the proxy (403 before quota) and by the
    user selector (/api/models)."""
    if model_name in _personal_grants(plan):
        return True
    allowed = plan_flags(plan).get("models")
    if isinstance(allowed, list) and allowed:
        return model_name in [str(m) for m in allowed]
    return True


# --- complexity router -----------------------------------------------


def _message_texts(messages: Any) -> str:
    # Fixed rules of the legacy router over the SAME window as the classifier
    # (select_text: current speech + short context in continuations). The agent's
    # system prompt (> 2000 chars, same on every turn) and the history made
    # EVERY turn become "complex" and go to the expensive model.
    return select_text(without_system(messages), 1_000_000)


def route_is_complex(messages: Any) -> bool:
    """Deterministic heuristic, no LLM: code (fence, decl, path),
    analysis request or long prompt (> ~2000 chars) ⇒ complex model."""
    text = _message_texts(messages)
    if not text:
        return False
    if len(text) > _LONG_PROMPT_CHARS:
        return True
    if "```" in text or _CODE_DECL_RE.search(text) or _CODE_PATH_RE.search(text):
        return True
    lowered = text.lower()
    return any(hint in lowered for hint in _COMPLEX_HINTS)


def _route_model_name(platform: Any, requested: Any, messages: Any) -> Any:
    """Target name before resolution: a real explicit one passes through; missing/
    auto with the router on picks complex×default via the classifier."""
    name = requested if isinstance(requested, str) and requested else None
    if name is not None and name != AUTO_MODEL:
        return name
    cfg = platform.store.get_router_config()
    if cfg and cfg["complex_enabled"]:
        # Whoever decides "complex?" is the configured classifier ([routing.
        # classifier]: heuristic by default, or the model). The two models
        # are still the admin's.
        complex_turn = _classify(platform, messages).tier in ("complex", "advanced")
        target = cfg["complex_model"] if complex_turn else cfg["default_model"]
        if target:
            return target
    return name  # None/auto → resolves to the default


# --- strategies (phase 5) ------------------------------------------------------


def _strategy_name(requested: Any) -> str | None:
    """"strategy:x" → "x" (normalized; local_only is an alias of local); None
    when the request is not a strategy."""
    if isinstance(requested, str) and requested.startswith(STRATEGY_PREFIX):
        return normalize_policy(requested[len(STRATEGY_PREFIX) :])
    return None


def _model_is_local(platform: Any, model_name: str) -> bool:
    """deployment_effective == 'local' with an ENABLED provider? Without a provider
    (legacy row) it is never local — the restriction is opt-in via registration.
    'private' counts as NOT local (fail-closed)."""
    for row in platform.store.list_models():
        if row["name"] == model_name:
            provider_id = row.get("provider_id")
            if not provider_id:
                return False
            provider = platform.store.get_provider(str(provider_id))
            return bool(
                provider
                and provider["enabled"]
                and deployment_effective(row.get("deployment"), bool(provider["local"]))
                == "local"
            )
    return False


def _strategy_unconfigured(sname: str, reason: str) -> JSONResponse:
    """Broken config is visible (503), never silently degrades — and in the
    local strategy that is a privacy constraint, not a preference."""
    return _err(
        503,
        f"strategy '{sname}' is not usable: {reason}",
        "strategy_unconfigured",
        detail={"strategy": sname},
    )


class _Resolved(NamedTuple):
    """Turn resolution result: model, eligible fallback, strategy label
    for usage and a ready error (exactly one of entry/error)."""

    entry: ModelEntry | None
    fallback: ModelEntry | None
    strategy: str
    error: JSONResponse | None
    # Origin of the decision (X-Nexus-Route-Source header): "classified" = automatic
    # choice (auto/missing/policy without a pinned model — the only case with
    # session affinity); "pinned" = strategy with a pinned model;
    # "explicit" = logical name. "affinity" is applied afterwards, by the proxy.
    source: str = "classified"
    # Audit (NAIE 4): ranking that decided (or, in shadow, that WOULD be the decision),
    # effective policy and the "shadow" winner — never affect execution.
    ranking: list[Any] | None = None
    policy: str = ""
    shadow_model: str = ""
    shadow_policy: str = ""


class _TurnReq(NamedTuple):
    """Request data the policies ranking uses beyond the messages."""

    reasoning: str | None = None  # requested level (header/inference), already normalized
    max_tokens: Any = None
    # [routing] shadow: the policies that fill gaps only rank and
    # record; the legacy selection is what serves.
    shadow: bool = False


def _row_deployment(store: Any, row: dict[str, Any]) -> str:
    """Effective deployment of the row: without an enabled provider it is never local
    (same fail-closed rule as _model_is_local)."""
    provider_id = row.get("provider_id")
    provider = store.get_provider(str(provider_id)) if provider_id else None
    if provider is not None and provider["enabled"]:
        return deployment_effective(row.get("deployment"), bool(provider["local"]))
    return "private" if row.get("deployment") == "private" else "cloud"


def _candidates(platform: Any) -> list[Candidate]:
    """Enabled DB catalog, resolvable (active provider) → ranking candidates.
    Empty DB ⇒ no candidates (the toml mirror follows the legacy path)."""
    out: list[Candidate] = []
    for row in platform.store.list_models():
        if not row["enabled"]:
            continue
        entry = _entry_from_row(platform, row)
        if entry is not None:
            out.append(Candidate(entry, _row_deployment(platform.store, row)))
    return out


def _classify(platform: Any, messages: Any) -> ClassifierResult:
    """Classifies the turn with the configured classifier ([routing.classifier]).
    Never raises: ONNX failure/timeout already returns the heuristic."""
    return get_runtime(effective_classifier_cfg(platform)).classify(without_system(messages))


def _classifier_version(platform: Any) -> str:
    """Version of the CONFIGURED classifier (stable across one-off fallbacks)."""
    return get_runtime(effective_classifier_cfg(platform)).version


def _classifier_audit(platform: Any, res: ClassifierResult, messages: Any) -> dict[str, Any]:
    """Audit trail columns: classifier used, score/tier of this classification
    and, in shadow mode, the ONNX opinion (resolved only at write time, to
    give the background thread time to finish)."""
    out: dict[str, Any] = {
        "classifier": res.label,
        "classifier_score": res.score,
        "classifier_tier": res.tier,
    }
    shadow = get_runtime(effective_classifier_cfg(platform)).shadow_result(messages)
    if shadow is not None:
        out["classifier_shadow_tier"], out["classifier_shadow_score"] = shadow
    return out


def _policy_ranking(
    platform: Any,
    plan: Any,
    policy: str,
    messages: Any,
    turn: _TurnReq,
    signal: TurnSignal | None = None,
    needs_vision: bool | None = None,
) -> list[Any]:
    """Ranking of the turn under the policy, with group gate and hard filters."""
    sig = signal or _classify(platform, messages).signal
    est = TurnEstimate(
        estimate_input_tokens(messages),
        estimate_output_tokens(sig.tier, turn.max_tokens),
        reasoning_allowance(turn.reasoning),
    )
    return rank(
        _candidates(platform),
        policy,
        sig,
        est,
        allowed=lambda name: model_allowed(plan, name),
        needs_vision=_has_image(messages) if needs_vision is None else needs_vision,
        reasoning=turn.reasoning,
    )


def policy_preview(store: Any, sname: str, plan: Any = None) -> list[Any]:
    """Eligible candidates (in choice order) of the policy for a neutral
    general/medium turn — feeds the admin/selector "policy" mode."""
    est = TurnEstimate(1000, estimate_output_tokens("medium"), 0)
    return survivors(
        rank(
            _candidates(SimpleNamespace(store=store)),
            normalize_policy(sname),
            TurnSignal("general", "medium"),
            est,
            allowed=lambda name: model_allowed(plan, name),
        )
    )


def _resolve_unpinned_strategy(
    platform: Any, plan: Any, sname: str, messages: Any, turn: _TurnReq
) -> _Resolved:
    """economy/balanced/performance/local WITHOUT a pinned model: ranking by the
    policy; the first wins and the next (allow_fallback) is the fallback. No
    eligible ⇒ 503 strategy_unconfigured — on local, fail-closed (never cloud)."""
    ranking = _policy_ranking(platform, plan, sname, messages, turn)
    ok = survivors(ranking)
    if not ok:
        if _has_image(messages) and survivors(
            _policy_ranking(platform, plan, sname, messages, turn, needs_vision=False)
        ):
            return _Resolved(None, None, "", _vision_unavailable())
        reason = (
            "no local model is available"
            if sname == "local"
            else "no eligible model for this policy"
        )
        return _Resolved(None, None, "", _strategy_unconfigured(sname, reason))
    fb = next((s.entry for s in ok[1:] if s.entry.allow_fallback), None)
    policy_pick = _Resolved(ok[0].entry, fb, sname, None, "classified", ranking, sname)
    if turn.shadow and sname != "local":  # local is fail-closed: never becomes legacy
        legacy = _resolve_legacy(platform, plan, AUTO_MODEL, messages)
        if legacy.error is not None:
            return policy_pick if _no_legacy_model(legacy) else legacy
        return legacy._replace(
            strategy=sname,
            ranking=ranking,
            shadow_model=ok[0].entry.name,
            shadow_policy=sname,
        )
    return policy_pick


def _resolve_explicit_strategy(
    platform: Any,
    plan: Any,
    sname: str,
    messages: Any = None,
    turn: _TurnReq = _TurnReq(),
) -> _Resolved:
    """economy/balanced/performance/local: model (+ fallback) from the row in
    model_strategies — admin's choice, no heuristic. Without a pinned model on the
    row, the policy ranks the catalog (_resolve_unpinned_strategy).
    Eligible fallback on the same failures as the normal flow (transport/5xx
    before the first chunk), gated by the group and, on local, also local."""
    store = platform.store
    row = store.get_strategy(sname)
    target = str(row["model"]) if row and row["model"] else None
    if not target:
        return _resolve_unpinned_strategy(platform, plan, sname, messages, turn)
    entry = resolve_model(platform, target)
    if entry is None:
        # configured but the model left/was disabled — 503, no degradation
        return _Resolved(
            None,
            None,
            "",
            _strategy_unconfigured(sname, f"model '{target}' is missing or disabled"),
        )
    if not entry.routing_enabled:
        return _Resolved(
            None,
            None,
            "",
            _strategy_unconfigured(sname, f"model '{target}' is excluded from routing"),
        )
    if not model_allowed(plan, entry.name):
        return _Resolved(
            None,
            None,
            "",
            _err(
                403,
                f"model not allowed for this group: {entry.name}",
                "model_not_allowed",
                detail={"model": entry.name, "strategy": sname},
            ),
        )
    if sname == "local" and not _model_is_local(platform, target):
        return _Resolved(
            None,
            None,
            "",
            _strategy_unconfigured(sname, f"model '{target}' is not on a local provider"),
        )
    fb_entry = None
    fb_name = str(row["fallback"]) if row and row["fallback"] else None
    if fb_name and fb_name != target:
        candidate = resolve_model(platform, fb_name)
        if (
            candidate is not None
            and candidate.allow_fallback
            and model_allowed(plan, candidate.name)
            and (sname != "local" or _model_is_local(platform, fb_name))
        ):
            fb_entry = candidate
    return _Resolved(entry, fb_entry, sname, None, "pinned", policy=sname)


_IMAGE_PART_TYPES = IMAGE_PART_TYPES
_IMAGE_TOKENS = IMAGE_TOKENS  # estimated fixed cost per image (does not measure the base64)
_is_image_part = is_image_part


def _has_image(messages: Any) -> bool:
    if not isinstance(messages, list):
        return False
    for msg in messages:
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list) and any(_is_image_part(p) for p in content):
            return True
    return False


def _vision_unavailable(detail: str = "") -> JSONResponse:
    return _err(
        422,
        "no model with image support is available for this request"
        + (f" ({detail})" if detail else ""),
        "vision_unavailable",
    )


def _pick_vision_model(platform: Any, plan: Any, sname: str) -> ModelEntry | None:
    """Another enabled model, allowed for the group and with vision: the router
    default if it has vision, otherwise the first by name. Under the local strategy the
    substitute must also be local (privacy constraint)."""
    cands: list[ModelEntry] = []
    for row in platform.store.list_models():  # already ordered by name
        if not row["enabled"] or not row.get("vision"):
            continue
        entry = _entry_from_row(platform, row)
        if entry is None or not entry.routing_enabled or not model_allowed(plan, entry.name):
            continue
        if sname == "local" and not _model_is_local(platform, entry.name):
            continue
        cands.append(entry)
    cfg = platform.store.get_router_config()
    preferred = cfg.get("default_model") if cfg else None
    for entry in cands:
        if entry.name == preferred:
            return entry
    return cands[0] if cands else None


def _resolve_for_turn(
    platform: Any,
    plan: Any,
    requested: Any,
    messages: Any,
    turn: _TurnReq = _TurnReq(),
) -> _Resolved:
    """Resolution + hard vision filter: a request with an image only runs on a model
    (and fallback) with vision=1."""
    resolved = _resolve_base(platform, plan, requested, messages, turn)
    if resolved.error is not None or not _has_image(messages):
        return resolved
    entry, fb = resolved.entry, resolved.fallback
    assert entry is not None
    if fb is not None and not fb.vision:
        fb = None  # a fallback without vision support never serves an image request
    if not entry.vision:
        explicit = (
            isinstance(requested, str)
            and bool(requested)
            and requested != AUTO_MODEL
            and _strategy_name(requested) is None
        )
        if explicit:
            return _Resolved(
                None, None, "", _vision_unavailable(f"model '{entry.name}' has no vision support")
            )
        entry = _pick_vision_model(platform, plan, resolved.strategy)
        if entry is None:
            return _Resolved(None, None, "", _vision_unavailable())
        if fb is not None and fb.name == entry.name:
            fb = None
        # the ranking did not decide this model swap: drop it from the audit
        return resolved._replace(entry=entry, fallback=fb, ranking=None)
    return resolved._replace(fallback=fb)


def _routable_alternative(platform: Any, plan: Any) -> ModelEntry | None:
    """Substitute for the automatic choice when the target has routing_enabled=0:
    router default, catalog default, then any enabled model —
    always routable and allowed for the group."""
    cfg = platform.store.get_router_config() or {}
    names: list[Any] = [cfg.get("default_model"), cfg.get("complex_model")]
    names += [r["name"] for r in platform.store.list_models() if r["is_default"]]
    names += [r["name"] for r in platform.store.list_models()]
    for name in names:
        if not name:
            continue
        cand = resolve_model(platform, name)
        if cand is not None and cand.routing_enabled and model_allowed(plan, cand.name):
            return cand
    return None


def _legacy_router_active(cfg: Any) -> bool:
    """Did the admin configure the router (default model and/or complex×default)?
    The admin's explicit intent wins: policies only fill the gap of
    whoever did NOT configure router_config."""
    return bool(
        cfg
        and (
            cfg["default_model"]
            or (cfg["complex_enabled"] and cfg["complex_model"])
        )
    )


def _resolve_auto_by_tier(
    platform: Any, plan: Any, messages: Any, turn: _TurnReq
) -> _Resolved | None:
    """auto/automatic without a legacy router: classifies the turn, maps tier →
    policy and ranks the catalog. None = no eligible model (the caller follows the
    legacy path, fail-open). The router_config fallback (admin intent)
    wins over the runner-up of the ranking."""
    signal = _classify(platform, messages).signal
    ranking = _policy_ranking(
        platform, plan, policy_for_tier(signal.tier), messages, turn, signal
    )
    ok = survivors(ranking)
    if not ok:
        return None
    entry = ok[0].entry
    cfg = platform.store.get_router_config()
    fb_name = cfg.get("fallback_model") if cfg else None
    fb = resolve_model(platform, fb_name) if fb_name else None
    if not (
        fb is not None
        and fb.name != entry.name
        and fb.allow_fallback
        and model_allowed(plan, fb.name)
    ):
        fb = next((s.entry for s in ok[1:] if s.entry.allow_fallback), None)
    return _Resolved(
        entry, fb, AUTOMATIC_STRATEGY, None, "classified", ranking, policy_for_tier(signal.tier)
    )


def _resolve_base(
    platform: Any,
    plan: Any,
    requested: Any,
    messages: Any,
    turn: _TurnReq = _TurnReq(),
) -> _Resolved:
    """Worker request → (model, eligible fallback, strategy label)
    or a ready error. See the module docstring for the full semantics."""
    sname = _strategy_name(requested)
    if sname is not None:
        if sname == AUTOMATIC_STRATEGY:
            requested = AUTO_MODEL  # same heuristic as "auto"
        elif sname in EXPLICIT_STRATEGIES:
            return _resolve_explicit_strategy(platform, plan, sname, messages, turn)
        else:
            return _Resolved(
                None,
                None,
                "",
                _err(404, f"unknown model: {requested!r}", "unknown_model"),
            )
    policy_pick: _Resolved | None = None
    if not (isinstance(requested, str) and requested and requested != AUTO_MODEL):
        # Automatic choice: the admin's complex×default router wins; without
        # it (and with a DB catalog) the policies fill the gap by tier.
        if not _legacy_router_active(platform.store.get_router_config()):
            policy_pick = _resolve_auto_by_tier(platform, plan, messages, turn)
            if policy_pick is not None and not turn.shadow:
                return policy_pick
    legacy = _resolve_legacy(platform, plan, requested, messages)
    if policy_pick is None:
        return legacy
    # Shadow: legacy serves; the policy is only recorded (shadow_*). Legacy with
    # no model at all (empty router + no default) = nothing to compare → policy.
    if legacy.error is not None:
        return policy_pick if _no_legacy_model(legacy) else legacy
    return legacy._replace(
        ranking=policy_pick.ranking,
        shadow_model=policy_pick.entry.name if policy_pick.entry else "",
        shadow_policy=policy_pick.policy,
    )


def _no_legacy_model(resolved: _Resolved) -> bool:
    """Did legacy have no model at all (empty router + no default)?"""
    err = resolved.error
    return err is not None and err.status_code in (404, 503)


def _resolve_legacy(
    platform: Any, plan: Any, requested: Any, messages: Any
) -> _Resolved:
    """Selection before the policies: complex×default router (router_config)
    or catalog default; an explicit name passes through."""
    name = _route_model_name(platform, requested, messages)
    entry = resolve_model(platform, name)
    if entry is None:
        return _Resolved(
            None, None, "", _err(404, f"unknown model: {name!r}", "unknown_model")
        )
    # AUTOMATIC choice (auto/missing/strategy:automatic) never lands on a model
    # with routing_enabled=0 — that one is only reachable by explicit logical name.
    explicit_name = (
        isinstance(requested, str) and bool(requested) and requested != AUTO_MODEL
    )
    if not explicit_name and not entry.routing_enabled:
        alt = _routable_alternative(platform, plan)
        if alt is None:
            return _Resolved(
                None,
                None,
                "",
                _err(
                    503,
                    "no model available for automatic routing",
                    "no_routable_model",
                ),
            )
        entry = alt
    # Per-group model gate: flags_json {"models": [...]} restricts the
    # catalog — missing/empty list = all allowed. Checked BEFORE the
    # quota: a denied model never reserves or consumes.
    if not model_allowed(plan, entry.name):
        return _Resolved(
            None,
            None,
            "",
            _err(
                403,
                f"model not allowed for this group: {entry.name}",
                "model_not_allowed",
                detail={"model": entry.name},
            ),
        )
    # Router fallback (automatic/direct path): candidate resolved
    # and allowed for the group — a denied model never runs, not even via
    # retry. Compared by NAME (the same model resolved again is not a
    # real fallback). Explicit strategies bring the ROW'S fallback.
    fb_entry = None
    cfg = platform.store.get_router_config()
    fb_name = cfg.get("fallback_model") if cfg else None
    candidate = resolve_model(platform, fb_name) if fb_name else None
    if (
        candidate is not None
        and candidate.name != entry.name
        and candidate.allow_fallback
        and model_allowed(plan, candidate.name)
    ):
        fb_entry = candidate
    # Usage label: "automatic" when the name came from the router (auto/
    # missing/strategy:automatic); an explicit real name is a direct choice ("").
    explicit = isinstance(requested, str) and bool(requested) and requested != AUTO_MODEL
    return _Resolved(
        entry,
        fb_entry,
        "" if explicit else AUTOMATIC_STRATEGY,
        None,
        "explicit" if explicit else "classified",
    )


# --- session affinity (NAIE 3.1) -------------------------------------------


class _AffinityCtx(NamedTuple):
    """What to write to session_routing_state after the turn outcome."""

    key: str
    tier: str
    domain: str
    policy: str
    fail_count: int  # count BEFORE the turn
    classifier_version: str = ""  # NAIE 5 / RT-026: who classified the stored tier
    reason: str = ""  # why it reused: tool_loop | same_or_lower_tier ("" = reclassified)


def _requested_key(requested: Any) -> str:
    """Normalized request = affinity key: "auto" (missing/auto),
    "strategy:<x>" or the logical name."""
    sname = _strategy_name(requested)
    if sname is not None:
        return f"{STRATEGY_PREFIX}{sname}"
    if isinstance(requested, str) and requested.strip() and requested.strip() != AUTO_MODEL:
        return requested.strip()
    return AUTO_MODEL


def _last_role(messages: Any) -> str | None:
    if isinstance(messages, list):
        for msg in reversed(messages):
            if isinstance(msg, dict):
                role = msg.get("role")
                return role if isinstance(role, str) else None
    return None


def _tier_index(tier: str) -> int:
    return TIERS.index(tier) if tier in TIERS else -1


def _entry_eligible(
    platform: Any,
    plan: Any,
    entry: ModelEntry,
    messages: Any,
    turn: _TurnReq,
    local_only: bool,
) -> bool:
    """Same hard filters as the ranking, applied to an already-known model
    (enabled/resolvable is checked by whoever resolved the name)."""
    if not entry.routing_enabled or not model_allowed(plan, entry.name):
        return False
    if _has_image(messages) and not entry.vision:
        return False
    if turn.reasoning in REASONING_LEVELS and not entry.reasoning_levels:
        return False
    if entry.context_window and estimate_input_tokens(messages) > entry.context_window:
        return False
    return not local_only or _model_is_local(platform, entry.name)


def _stored_resolved(
    platform: Any,
    plan: Any,
    state: dict[str, Any],
    messages: Any,
    turn: _TurnReq,
    fresh: _Resolved,
) -> _Resolved | None:
    """Model (+ fallback) stored for the session, if still eligible; None = the
    model went offline/was restricted (the affinity is dissolved)."""
    local_only = fresh.strategy == "local"
    name = str(state["selected_model"])
    entry = resolve_model(platform, name)
    # the toml mirror resolves an unknown name to the default — not the same model
    if entry is None or entry.name != name:
        return None
    if not _entry_eligible(platform, plan, entry, messages, turn, local_only):
        return None
    fb: ModelEntry | None = None
    fb_name = state.get("fallback_model")
    if fb_name and fb_name != entry.name:
        cand = resolve_model(platform, str(fb_name))
        if (
            cand is not None
            and cand.name == fb_name
            and cand.allow_fallback
            and _entry_eligible(platform, plan, cand, messages, turn, local_only)
        ):
            fb = cand
    if fb is None and fresh.fallback is not None and fresh.fallback.name != entry.name:
        fb = fresh.fallback  # already passed the turn resolution filters
    return _Resolved(entry, fb, fresh.strategy, None, "affinity")


def _apply_affinity(
    platform: Any,
    plan: Any,
    user_id: str,
    session_id: str,
    key: str,
    messages: Any,
    turn: _TurnReq,
    fresh: _Resolved,
) -> tuple[_Resolved, _AffinityCtx]:
    """Automatic choice within a session: reuses the stored model
    (stability + provider prompt cache). Inside a tool
    loop (last message is not from the user) it ALWAYS reuses; on a
    new message it only switches if the tier ROSE (ratchet — never downgrades within the
    conversation; explicit strategies skip the ratchet and re-rank on every user message).
    Discarded row: 2 consecutive failures or ineligible model."""
    store = platform.store
    signal = _classify(platform, messages).signal
    cls_version = _classifier_version(platform)
    state = store.get_session_routing(user_id, session_id, key)
    had_row = state is not None
    stored: _Resolved | None = None
    if state is not None and int(state["fail_count"]) >= AFFINITY_FAIL_RESET:
        state = None  # repeated failure: reclassify from scratch
    # RT-026: a tier stored by another classifier/threshold does not count. A legacy
    # row ('') came from the heuristic, so it equals heuristic-1.
    if state is not None and (state.get("classifier_version") or HEURISTIC_VERSION) != cls_version:
        state = None
    if state is not None:
        stored = _stored_resolved(platform, plan, state, messages, turn, fresh)
        if stored is None:
            state = None  # stored model is no longer eligible
    if state is None:
        if had_row:
            store.clear_session_routing(user_id, session_id, key)
    else:
        assert stored is not None
        in_tool_loop = _last_role(messages) not in (None, "user")
        # An explicit strategy (economy/balanced/performance/local) is the user's/admin's
        # policy, not a guess: the heuristic tier has no say, so there is no ratchet. A
        # model stored on an earlier message (e.g. a cheap one) must never stick under
        # "Performance". The tool loop of the SAME turn still reuses the pick (stability,
        # provider prompt cache); the next user message is ranked again.
        explicit_strategy = fresh.strategy in EXPLICIT_STRATEGIES
        keeps_tier = not explicit_strategy and _tier_index(signal.tier) <= _tier_index(
            str(state["tier"])
        )
        if in_tool_loop or keeps_tier:
            # Model and tier stay (ratchet), but the DOMAIN is that of the current request: the hint
            # ("code", "text"…) and the audit describe this message, not the first
            # of the conversation. In a tool loop the last item is a tool result,
            # so the stored domain applies.
            ctx = _AffinityCtx(
                key,
                str(state["tier"]),
                str(state["domain"]) if in_tool_loop else signal.domain,
                str(state["effective_policy"]),
                int(state["fail_count"]),
                cls_version,
                "tool_loop" if in_tool_loop else "same_or_lower_tier",
            )
            return stored, ctx
    policy = (
        policy_for_tier(signal.tier) if fresh.strategy == AUTOMATIC_STRATEGY else fresh.strategy
    )
    return fresh, _AffinityCtx(key, signal.tier, signal.domain, policy, 0, cls_version)


def _record_affinity(
    store: Any,
    user_id: str,
    session_id: str,
    ctx: _AffinityCtx,
    resolved: _Resolved,
    effective_reasoning: str,
    outcome: str,
) -> None:
    """Writes the state after the turn. outcome: "clean" (the primary served on the
    first try → reset), "degraded" (another attempt served, or all failed
    → +1) or "neutral" (client 4xx error — says nothing about the model)."""
    entry = resolved.entry
    assert entry is not None
    fail = {"clean": 0, "degraded": ctx.fail_count + 1}.get(outcome, ctx.fail_count)
    store.upsert_session_routing(
        user_id,
        session_id,
        ctx.key,
        selected_model=entry.name,
        fallback_model=resolved.fallback.name if resolved.fallback else None,
        tier=ctx.tier,
        domain=ctx.domain,
        effective_policy=ctx.policy,
        effective_reasoning=effective_reasoning,
        fail_count=fail,
        classifier_version=ctx.classifier_version,
    )


def _escalation_pool(
    platform: Any, plan: Any, messages: Any, turn: _TurnReq, local_only: bool
) -> list[ModelEntry]:
    """Escalation candidates: `performance` ranking (under the local strategy,
    the `local` ranking — local models only). Ranking failure = no escalation
    (never takes the request down; on local that is also fail-closed)."""
    try:
        ranking = _policy_ranking(
            platform, plan, "local" if local_only else "performance", messages, turn
        )
    except Exception:
        _log.warning("escalation ranking failed", exc_info=True)
        return []
    return [s.entry for s in survivors(ranking)]


# --- proxy -------------------------------------------------------------------


def _estimate(request_body: dict[str, Any], entry: ModelEntry) -> tuple[int, int, float]:
    """(est_input_tokens, est_output_tokens, est_usd) — reserva conservadora."""
    est_in = estimate_input_tokens(request_body.get("messages", []))
    est_out = int(request_body.get("max_tokens") or 4096)
    est_usd = (
        est_in / 1e6 * entry.input_price_per_mtok
        + est_out / 1e6 * entry.output_price_per_mtok
    )
    return est_in, est_out, est_usd


def _upstream_headers(entry: ModelEntry, auth: str | None) -> dict[str, str]:
    # auth = resolved key (upstream_auth_token): decrypted from the provider,
    # from the legacy env, or None — a local provider without a key does NOT send Authorization.
    return {"Authorization": f"Bearer {auth}"} if auth else {}


def _provider_auth(platform: Any, provider: dict[str, Any]) -> str | None:
    """Auth of a standalone provider (v2.1): decrypted api_key_enc > api_key_env
    (legacy env var) > None. The plaintext exists only in request memory —
    never on disk, log or error. Unreadable ciphertext (rotated secret) ⇒
    None: the upstream answers a visible 401 instead of a cryptographic error."""
    enc = str(provider.get("api_key_enc") or "")
    if enc:
        try:
            return decrypt_secret(platform.auth._secret, enc)
        except Exception:
            # Only the id goes to the log — never key/ciphertext. Without this, a rotated
            # secret shows up merely as "invalid key" (upstream 401).
            _log.warning(
                "provider %s: stored api key could not be decrypted"
                " (gateway secret rotated?) — sending no Authorization",
                provider.get("id"),
            )
            return None
    env_name = str(provider.get("api_key_env") or "")
    return os.environ.get(env_name) if env_name else None


def upstream_auth_token(platform: Any, entry: ModelEntry) -> str | None:
    """Upstream key for the resolved model, in v2.1 order (§7.5):
    provider api_key_enc (decrypted) > api_key_env (env var, legacy S1)
    > None (no Authorization — local provider without a key). A row with a provider
    uses ONLY the provider's auth (it wins at resolution, like base_url);
    a legacy row without a provider uses its own api_key_env — as always. The
    plaintext exists only in request memory — never on disk/log/error."""
    if entry.provider_id:  # stamped by _entry_from_row at resolution
        provider = platform.store.get_provider(entry.provider_id)
        if provider is not None:
            return _provider_auth(platform, provider)
        # provider deleted between resolution and send — falls back to the entry's env
    # legacy row without a provider or toml mirror: the entry's own env
    env_name = entry.api_key_env
    return os.environ.get(env_name) if env_name else None


@dataclass
class _Turn:
    """Everything ONE chat request carries through its phases (routing, quota,
    ladder, response shaping, audit). Built by `_route_request`."""

    platform: Any
    user_id: str
    plan: Any
    body: dict[str, Any]
    messages: Any
    session_id: str
    reasoning_req: str | None
    turn: _TurnReq
    resolved: _Resolved  # after affinity
    entry: ModelEntry  # primary
    affinity: _AffinityCtx | None
    ranking: Any
    policy_label: str | None
    shadow_model: str | None
    shadow_policy: str | None
    started: float
    est_in: int
    est_out: int
    est_usd: float
    cls_result: ClassifierResult | None = None
    acct: TurnAccounting | None = None

    @property
    def route_source(self) -> str:
        return self.resolved.source

    @property
    def strategy(self) -> str | None:
        return self.resolved.strategy

    @property
    def fb_entry(self) -> ModelEntry | None:
        return self.resolved.fallback

    @property
    def signal(self) -> Any:
        assert self.cls_result is not None
        return self.cls_result.signal

    @property
    def ttft_s(self) -> float:
        return float(getattr(self.platform.config, "ttft_timeout_s", 0.0) or 0.0)

    def meta(self, n: int) -> dict[str, str]:
        aff = self.affinity
        return {
            ATTEMPTS_HEADER: str(n),
            ROUTE_SOURCE_HEADER: self.route_source,
            TIER_HEADER: str(aff.tier if aff else self.signal.tier),
            DOMAIN_HEADER: str(aff.domain if aff else self.signal.domain),
        }

    def res_for(self, att: Attempt) -> Resolution:
        # Reasoning resolved PER ATTEMPT (each model declares its own levels;
        # escalation goes up one level); `res` keeps the winner's for the header.
        requested = att.reasoning_override or self.reasoning_req
        return _attempt_reasoning(
            self.platform,
            self.body,
            att.entry,
            _default_reasoning(self.strategy, requested),
        )

    def remember(self, outcome: str, effective: str) -> None:
        if self.affinity is not None:
            try:
                _record_affinity(
                    self.platform.store,
                    self.user_id,
                    self.session_id,
                    self.affinity,
                    self.resolved,
                    effective,
                    outcome,
                )
            except Exception:  # affinity is an optimization — never takes down the request
                _log.warning("session affinity write failed", exc_info=True)

    def record(
        self, status: str, http_status: int | None, used: ModelEntry, res: Resolution, n: int
    ) -> None:
        # Audit trail (NAIE 4): routing metadata only — never content.
        # Never takes down or delays the request: a failure becomes a warning.
        assert self.acct is not None
        aff, fb = self.affinity, self.fb_entry
        try:
            self.platform.store.insert_routing_decision(
                user_id=self.user_id,
                session_id=self.session_id or None,
                requested=_requested_key(self.body.get("model")),
                route_source=self.route_source,
                strategy=self.strategy,
                domain=aff.domain if aff else self.signal.domain,
                tier=aff.tier if aff else self.signal.tier,
                policy=self.policy_label,
                reasoning_requested=self.reasoning_req or "",
                reasoning_effective=res.effective,
                model=used.name,
                upstream_model=used.upstream_model,
                provider_id=used.provider_id or "",
                fallback_model=fb.name if fb else None,
                attempts=n,
                fallback_used=int(used.name != self.entry.name),
                candidates_json=_candidates_json(self.ranking) if self.ranking else None,
                cost_estimate_usd=self.acct.est_cost(used, res),
                cost_actual_usd=self.acct.settled.get("cost") if status != "error" else None,
                latency_ms=int((time.monotonic() - self.started) * 1000),
                status=status,
                http_status=http_status,
                shadow_model=self.shadow_model or None,
                shadow_policy=self.shadow_policy or None,
                affinity_reason=(
                    aff.reason if aff is not None and self.route_source == "affinity" else None
                ),
                **_classifier_audit(self.platform, self.cls_result, self.messages),
            )
        except Exception:
            _log.warning("routing decision write failed", exc_info=True)


@dataclass
class _Run:
    """Mutable state of the attempt ladder (what the last executed attempt saw)."""

    entry: ModelEntry
    attempts: list[Attempt]
    last_att: Attempt
    res: Resolution | None = None
    attempted: int = 0
    failure_class: str | None = None
    kind: str = ""
    payload: Any = None
    status: int | None = None

    def begin(self, att: Attempt, turn: _Turn) -> None:
        self.attempted += 1
        self.entry = att.entry
        self.last_att = att
        self.res = turn.res_for(att)

    def outcome(self) -> str:
        # for affinity: see _record_affinity
        if self.kind == "ok":
            return "clean" if self.last_att.kind == PRIMARY else "degraded"
        return "degraded" if retriable_failure(self.status) else "neutral"


async def _read_request(request: Request) -> tuple[dict[str, Any], str | None] | JSONResponse:
    """Validation: JSON object body → (body without `inference`, requested reasoning)."""
    try:
        body = await request.json()
    except Exception:
        return _err(400, "invalid JSON body", "invalid_request_error")
    if not isinstance(body, dict):
        return _err(400, "invalid JSON body", "invalid_request_error")
    # NAIE: requested reasoning level — header wins over the body. `inference` is
    # ALWAYS removed from the body (never leaks upstream), even if ignored.
    body = dict(body)
    inference = body.pop("inference", None)
    reasoning_req = parse_reasoning(request.headers.get("x-nexus-reasoning"))
    if reasoning_req is None and isinstance(inference, dict):
        reasoning_req = parse_reasoning(inference.get("reasoning"))
    return body, reasoning_req


def _route_request(
    request: Request,
    platform: Any,
    user_id: str,
    body: dict[str, Any],
    reasoning_req: str | None,
    started: float,
) -> _Turn | Response:
    """Model/route resolution (+ session affinity) and the quota estimate."""
    user = platform.store.get_user(user_id)
    plan = platform.store.get_plan(user["plan_id"]) if user else None
    messages = body.get("messages", [])
    turn = _TurnReq(
        reasoning_req,
        body.get("max_tokens"),
        getattr(platform.config, "shadow", False) is True,
    )
    resolved = _resolve_for_turn(platform, plan, body.get("model"), messages, turn)
    if resolved.error is not None:
        return resolved.error
    if resolved.entry and _personal_denied(resolved.entry, user_id, plan):  # same answer as a name that does not exist
        return _err(404, f"unknown model: {body.get('model')!r}", "unknown_model")
    # Chat session that originated the request (header set by the core
    # LLM client) — size-limited; missing ⇒ "" ⇒ usage without a session.
    session_id = (request.headers.get("x-nexus-session-id") or "").strip()[:128]
    # Session affinity (3.1): only on automatic choice and with a known session.
    affinity: _AffinityCtx | None = None
    # Audit (NAIE 4): what decided/would have decided, BEFORE affinity swaps the
    # _Resolved (affinity reuses the model and runs no ranking).
    ranking, policy_label = resolved.ranking, resolved.policy
    shadow_model, shadow_policy = resolved.shadow_model, resolved.shadow_policy
    if session_id and resolved.source == "classified":
        resolved, affinity = _apply_affinity(
            platform,
            plan,
            user_id,
            session_id,
            _requested_key(body.get("model")),
            messages,
            turn,
            resolved,
        )
    entry = resolved.entry
    assert entry is not None
    if resolved.source == "affinity":
        assert affinity is not None
        policy_label = affinity.policy
        ranking = ranking if shadow_model else None
    est_in, est_out, est_usd = _estimate(body, entry)
    return _Turn(
        platform, user_id, plan, body, messages, session_id, reasoning_req, turn,
        resolved, entry, affinity, ranking, policy_label, shadow_model, shadow_policy,
        started, est_in, est_out, est_usd,
    )  # fmt: skip


def _reserve_quota(t: _Turn) -> JSONResponse | None:
    decision: QuotaDecision = t.platform.quota.check_and_reserve(t.user_id, t.plan, t.est_usd)
    if decision.allowed:
        return None
    return _err(
        402,
        f"quota exceeded ({decision.gate} gate) — resets left: {decision.resets_left}",
        "quota_exceeded",
        detail={"gate": decision.gate, "resets_left": decision.resets_left},
    )


def _plan_ladder(t: _Turn) -> list[Attempt]:
    # Attempt ladder (3.2): primary → retry on the same model → fallback →
    # escalation. Escalation only exists on the AUTOMATIC choice: a model by name
    # and a strategy with a pinned model are explicit choices — switching models
    # on our own would break the pin (retry and configured fallback remain).
    # The pool is only ranked if there is budget.
    platform = t.platform
    # A conversation with the model of this Mac never continues on another provider's servers.
    local_only = t.strategy == "local" or is_managed(t.entry.provider_id)
    max_total = int(getattr(platform.config, "max_total_attempts", DEFAULT_MAX_TOTAL))
    return plan_attempts(
        t.entry,
        t.fb_entry,
        _escalation_pool(platform, t.plan, t.messages, t.turn, local_only)
        # shadow: legacy serves — escalation (derived from the policies) is left out
        if max_total >= 3
        and t.route_source in ("classified", "affinity")
        and not t.shadow_policy
        else [],
        t.reasoning_req,
        max_total,
        local_only=local_only,
        is_local=lambda e: _model_is_local(platform, e.name),
    )


async def _run_buffered(t: _Turn, run: _Run) -> None:
    client: httpx.AsyncClient = t.platform.upstream_client
    for att in run.attempts:
        if should_skip(att, run.failure_class, run.entry):
            continue
        run.begin(att, t)
        run.kind, run.payload = await _post_once(client, t.platform, t.body, run.entry, run.res)
        http = run.kind == "http"
        run.status = run.payload.status_code if http else None
        run.failure_class = retry_class(run.status, run.payload.content if http else None)
        if run.kind == "ok" or run.failure_class is None:
            break


async def _run_streaming(t: _Turn, run: _Run) -> None:
    # A retry only applies while the failure is detected before the first chunk
    # reaches the client (initial send or non-200 status). After the 200 the
    # stream continues — an error mid-stream releases the reservation, without duplicating chunks.
    client: httpx.AsyncClient = t.platform.upstream_client
    for att in run.attempts:
        if should_skip(att, run.failure_class, run.entry):
            continue
        run.begin(att, t)
        run.kind, run.payload = await _open_once(
            client, t.platform, t.body, run.entry, run.res, t.ttft_s
        )
        run.status = run.payload.status_code if run.kind == "http" else None
        if run.kind == "http":
            await run.payload.aread()  # error bodies are small; the quota check reads it
            run.failure_class = retry_class(run.status, run.payload.content)
        elif run.kind == "ttft":
            run.failure_class = TTFT
        else:
            run.failure_class = TRANSIENT if run.kind == "transport" else None
        if run.kind == "ok" or run.failure_class is None or att is run.attempts[-1]:
            break
        if run.kind == "http":
            await _drain(run.payload)  # returns the connection to the pool before retrying


async def _failure_response(t: _Turn, run: _Run, *, streamed: bool) -> Response | None:
    """Error mapping: the ladder ended without a usable upstream answer.
    ttft ⇒ 504, transport ⇒ 502, http ⇒ the upstream's own status/body."""
    assert t.acct is not None and run.res is not None
    if run.kind == "ttft":
        t.acct.release()
        t.record("error", 504, run.entry, run.res, run.attempted)
        failure = _err(504, "upstream provider produced no first token in time", "upstream_timeout")
    elif run.kind == "transport":
        t.acct.release()
        t.record("error", 502, run.entry, run.res, run.attempted)
        failure = _err(502, "upstream provider unreachable", "upstream_error")
    elif run.kind == "http":
        payload = run.payload
        if streamed:
            content = await payload.aread()
            await payload.aclose()
        else:
            content = payload.content
        t.acct.release()
        t.record("error", run.status, run.entry, run.res, run.attempted)
        return Response(
            content=content,
            status_code=payload.status_code,
            media_type=payload.headers.get("content-type", "application/json"),
            headers=t.meta(run.attempted),
        )
    else:
        return None
    failure.headers.update(t.meta(run.attempted))
    return failure


def _buffered_success(t: _Turn, run: _Run) -> JSONResponse:
    assert t.acct is not None and run.res is not None
    data = run.payload
    t.acct.reconcile_with_usage(run.entry, data.get("usage"))
    t.record("ok", 200, run.entry, run.res, run.attempted)
    return JSONResponse(
        data,
        status_code=200,
        headers={
            REASONING_HEADER: run.res.effective,
            **t.acct.cost_headers(run.entry, run.res),
            **t.meta(run.attempted),
        },
    )


async def _metered_stream(t: _Turn, run: _Run, upstream: Any) -> AsyncIterator[bytes]:
    """Passes the upstream bytes through; accounts once the stream ends."""
    assert t.acct is not None and run.res is not None
    entry, res, attempted = run.entry, run.res, run.attempted
    buf = b""
    completed = False
    upstream_failed = False
    try:
        async for chunk in upstream.aiter_bytes():
            buf += chunk
            if len(buf) > 1_000_000:
                buf = buf[-262_144:]  # only the tail matters (usage comes at the end)
            yield chunk
        completed = True
    except httpx.HTTPError:
        upstream_failed = True  # upstream error mid-stream ≠ client abort
        raise
    finally:
        await upstream.aclose()
        if completed:
            t.acct.reconcile_with_usage(entry, last_stream_usage(buf))
            t.record("ok", 200, entry, res, attempted)
        else:
            t.acct.release()
            t.record("error" if upstream_failed else "client_abort", 200, entry, res, attempted)


def _streaming_response(t: _Turn, run: _Run) -> StreamingResponse:
    assert t.acct is not None and run.res is not None
    return StreamingResponse(
        _metered_stream(t, run, run.payload),
        status_code=200,
        media_type="text/event-stream",
        headers={
            "cache-control": "no-store",
            REASONING_HEADER: run.res.effective,
            **t.acct.cost_headers(run.entry, run.res),
            **t.meta(run.attempted),
        },
    )


async def _begin_turn(request: Request, started: float) -> _Turn | Response:
    """Validation → routing → quota reservation → classification."""
    platform = request.app.state.platform
    handle, auth_error = _instance_handle(request)
    if auth_error is not None:
        return auth_error
    parsed = await _read_request(request)
    if isinstance(parsed, JSONResponse):
        return parsed
    body, reasoning_req = parsed
    t = _route_request(request, platform, handle.user_id, body, reasoning_req, started)
    if isinstance(t, Response):
        return t
    denied = _reserve_quota(t)
    if denied is not None:
        return denied
    t.cls_result = _classify(platform, t.messages)
    t.acct = TurnAccounting(
        platform,
        t.user_id,
        est_in=t.est_in,
        est_out=t.est_out,
        est_usd=t.est_usd,
        strategy=t.strategy,
        session_id=t.session_id,
        max_tokens=body.get("max_tokens"),
        tier=t.signal.tier,
    )
    return t


@router.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    started = time.monotonic()
    t = await _begin_turn(request, started)
    if isinstance(t, Response):
        return t
    assert t.acct is not None
    attempts = _plan_ladder(t)
    if not attempts:  # only happens with a non-local primary under the local strategy
        t.acct.release()
        return _strategy_unconfigured(t.strategy, "no local model is available")
    run = _Run(t.entry, attempts, attempts[0])
    streamed = bool(t.body.get("stream"))
    await (_run_streaming if streamed else _run_buffered)(t, run)
    assert run.res is not None
    t.remember(run.outcome(), run.res.effective)
    failure = await _failure_response(t, run, streamed=streamed)
    if failure is not None:
        return failure
    return _streaming_response(t, run) if streamed else _buffered_success(t, run)


# Strategy defaults: `auto`/absent reasoning would leave the model on ITS OWN default
# (often thinking high), which made cheap models loop. Economy pins `medium`
# instead; an explicit level from the client (including `off`) always wins.
_STRATEGY_DEFAULT_REASONING = {"economy": "medium"}


def _default_reasoning(strategy: str | None, requested: str | None) -> str | None:
    if requested in (None, "auto"):
        return _STRATEGY_DEFAULT_REASONING.get(strategy or "", requested)
    return requested


def _attempt_reasoning(
    platform: Any, body: dict[str, Any], entry: ModelEntry, requested: str | None
) -> Resolution:
    """Resolves reasoning for ONE model (local provider ⇒ enable_thinking)."""
    return resolve_reasoning(
        requested, entry, local=_model_is_local(platform, entry.name), body=body
    )


async def _upstream(platform: Any, entry: ModelEntry) -> tuple[str, str | None]:
    """Address and key for one attempt. The local model's change at every start of its process,
    so they are asked for, never stored."""
    if is_managed(entry.provider_id):
        return await platform.local_models.endpoint(entry.upstream_model)
    return entry.base_url, upstream_auth_token(platform, entry)


def _local_failure(exc: LocalModelError) -> httpx.Response:
    # 424: not in retry_class, so nothing is retried and the message reaches the user
    return httpx.Response(424, json={"error": {"code": exc.code, "message": exc.message}})


async def _post_once(
    client: httpx.AsyncClient,
    platform: Any,
    body: dict[str, Any],
    entry: ModelEntry,
    res: Resolution | None = None,
) -> tuple[str, Any]:
    """One non-streaming attempt: ("ok", data) | ("http", Response) |
    ("transport", None). Auth is resolved PER ATTEMPT — the fallback may
    belong to another provider, with another key. `res` = reasoning resolved
    for THIS attempt (patch applied to the body)."""
    payload = {**body, **(res.payload_patch if res else {}), "model": entry.upstream_model}
    try:
        base_url, token = await _upstream(platform, entry)
    except LocalModelError as exc:
        return "http", _local_failure(exc)
    headers = _upstream_headers(entry, token)
    try:
        resp = await client.post(
            f"{base_url}/chat/completions", json=payload, headers=headers
        )
    except Exception:
        return "transport", None
    if resp.status_code != 200:
        return "http", resp
    return "ok", resp.json()


async def _open_once(
    client: httpx.AsyncClient,
    platform: Any,
    body: dict[str, Any],
    entry: ModelEntry,
    res: Resolution | None = None,
    ttft_s: float = 0.0,
) -> tuple[str, Any]:
    """Opens the upstream stream: ("ok", open Response) | ("http", Response) |
    ("transport", None) | ("ttft", None). Auth per attempt, as in _post_once.
    With `ttft_s` > 0 the headers AND the first body chunk must arrive within
    that budget, else ("ttft", None): the first chunk is read here and handed
    back through _PrefetchedStream."""
    try:
        base_url, token = await _upstream(platform, entry)
    except LocalModelError as exc:
        return "http", _local_failure(exc)
    if is_managed(entry.provider_id):
        ttft_s = 0.0  # loading the model and reading a long prompt are not a stalled provider
    req = client.build_request(
        "POST",
        f"{base_url}/chat/completions",
        json={
            **body,
            **(res.payload_patch if res else {}),
            "model": entry.upstream_model,
        },
        headers=_upstream_headers(entry, token),
        timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=60.0),
    )
    started = time.monotonic()
    try:
        if ttft_s > 0:
            upstream = await asyncio.wait_for(client.send(req, stream=True), ttft_s)
        else:
            upstream = await client.send(req, stream=True)
    except asyncio.TimeoutError:
        return "ttft", None
    except Exception:
        return "transport", None
    if upstream.status_code != 200:
        return "http", upstream
    if ttft_s <= 0:
        return "ok", upstream
    it = upstream.aiter_bytes().__aiter__()
    remaining = max(0.001, ttft_s - (time.monotonic() - started))
    try:
        first: bytes | None = await asyncio.wait_for(it.__anext__(), remaining)
    except StopAsyncIteration:
        first = None  # empty body: nothing to wait for
    except asyncio.TimeoutError:
        await upstream.aclose()
        return "ttft", None
    except Exception:
        await upstream.aclose()
        return "transport", None
    return "ok", _PrefetchedStream(upstream, it, first)
