# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""NAIE phase 2 (gateway): routing policies + cost estimator.

Unit (classify_turn, weights, rank, estimator) and integration with the proxy
(strategies without a pinned model, `auto` without router_config, local fail-closed,
cost header) and with the admin strategies endpoint (mode/preview).

Hermetic: same pattern as test_naie_gateway (real store in tmp_path,
upstream MockTransport)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nexus_platform_server import routes_models
from nexus_platform_server.config import ModelEntry
from nexus_platform_server.cost_estimator import (
    IMAGE_TOKENS,
    TurnEstimate,
    estimate_cost,
    estimate_input_tokens,
    estimate_output_tokens,
    reasoning_allowance,
)
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.llm_proxy import (
    COST_HEADER,
    _strategy_name,
    chat_completions,
    route_is_complex,
)
from nexus_platform_server.policies import (
    POLICY_WEIGHTS,
    Candidate,
    TurnSignal,
    classify_turn,
    normalize_policy,
    policy_for_tier,
    rank,
    survivors,
)
from test_models_router import (
    _UPSTREAM_OK,
    RouterPayload,
    _chat,
    _config,
    _llm_platform,
    _LLMRequest,
    _request,
    _ScriptedUpstream,
    _sse,
)
from test_models_v2 import _add_provider


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")


def _msgs(text: str) -> list[dict[str, Any]]:
    return [{"role": "user", "content": text}]


# ── classify_turn ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "domain"),
    [
        ("corrija isto\n```py\nx = 1\n```", "coding"),
        ("olha o arquivo src/app/main.py", "coding"),
        ("Traceback (most recent call last):\n  File x", "coding"),
        ("class Foo: ...", "coding"),
        ("prove que a raiz de 2 é irracional", "reasoning"),
        ("por que o céu é azul?", "reasoning"),
        ("quanto é 12 + 30", "reasoning"),
        ("resuma este texto para mim", "writing"),
        ("write an email to my boss", "writing"),
        ("translate this sentence", "writing"),
        ("oi, tudo bem?", "general"),
    ],
)
def test_classify_domain(text: str, domain: str) -> None:
    assert classify_turn(_msgs(text)).domain == domain


def test_classify_domain_follows_last_user_message() -> None:
    msgs = [
        {"role": "user", "content": "```py\nx=1\n```"},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "valeu, agora resuma"},
    ]
    assert classify_turn(msgs).domain == "writing"


def test_classify_tiers() -> None:
    assert classify_turn(_msgs("oi")) == TurnSignal("general", "simple")
    assert classify_turn([]).tier == "simple"
    assert classify_turn(None).tier == "simple"
    assert classify_turn(_msgs("a" * 700)).tier == "medium"  # medium prompt
    assert classify_turn(_msgs("```py\nx=1\n```")).tier == "complex"
    long_trace = "Traceback (most recent call last):\n" + "x" * 2100 + "\n```a```"
    assert classify_turn(_msgs(long_trace)).tier == "advanced"


def test_classify_tier_history_and_tool_results() -> None:
    chat = [{"role": "user" if i % 2 == 0 else "assistant", "content": "ok"} for i in range(8)]
    assert classify_turn(chat).tier == "medium"  # long history alone
    tools = [{"role": "tool", "content": "r"} for _ in range(5)]
    assert classify_turn([{"role": "user", "content": "oi"}, *tools]).tier == "complex"
    steps = _msgs("faça passo a passo\n1. a\n2. b\n3. c")
    assert classify_turn(steps).tier == "medium"


@pytest.mark.parametrize(
    "text",
    ["```x```", "def foo(): pass", "veja a/b.py", "x" * 2100, "analise isto", "compare a e b"],
)
def test_classify_never_below_complex_when_legacy_router_says_complex(text: str) -> None:
    assert route_is_complex(_msgs(text)) is True
    assert classify_turn(_msgs(text)).tier in ("complex", "advanced")


def test_route_is_complex_legacy_unchanged() -> None:
    assert route_is_complex(_msgs("oi")) is False
    assert route_is_complex([]) is False
    assert route_is_complex(_msgs("x" * 700)) is False  # medium is not complex in legacy


# ── pesos / mapeamentos ──────────────────────────────────────────────────────


def test_policy_weights_sum_to_one_and_shape() -> None:
    for name, w in POLICY_WEIGHTS.items():
        assert set(w) == {"quality", "cost", "latency", "reliability"}, name
        assert sum(w.values()) == pytest.approx(1.0), name
    assert POLICY_WEIGHTS["economy"]["cost"] > POLICY_WEIGHTS["balanced"]["cost"]
    assert POLICY_WEIGHTS["balanced"]["cost"] > POLICY_WEIGHTS["performance"]["cost"]
    assert POLICY_WEIGHTS["performance"]["quality"] > POLICY_WEIGHTS["economy"]["quality"]


def test_tier_mapping_and_aliases() -> None:
    assert policy_for_tier("simple") == "economy"
    assert policy_for_tier("medium") == "balanced"
    assert policy_for_tier("complex") == "performance"
    assert policy_for_tier("advanced") == "performance"
    assert normalize_policy("local_only") == "local" and normalize_policy(" Local ") == "local"
    assert _strategy_name("strategy:local_only") == "local"
    assert _strategy_name("strategy:Economy") == "economy"


# ── estimador ────────────────────────────────────────────────────────────────


def test_estimate_input_tokens_chars_over_four_and_images() -> None:
    msgs = _msgs("a" * 400)
    assert estimate_input_tokens(msgs) == -(-len(json.dumps(msgs)) // 4)
    img = [{"role": "user", "content": [
        {"type": "text", "text": "x"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 10000}},
    ]}]
    # base64 is not part of the measurement: only the text + fixed cost per image
    assert IMAGE_TOKENS <= estimate_input_tokens(img) < IMAGE_TOKENS + 100
    assert estimate_input_tokens([]) >= 1
    assert estimate_input_tokens(None) >= 1


def test_estimate_output_and_reasoning() -> None:
    outs = [estimate_output_tokens(t) for t in ("simple", "medium", "complex", "advanced")]
    assert outs == sorted(outs) and len(set(outs)) == 4
    assert estimate_output_tokens("advanced", 100) == 100  # max_tokens limita
    assert estimate_output_tokens("simple", 10**6) == outs[0]
    assert estimate_output_tokens("simple", 0) == outs[0]  # invalid is ignored
    levels = [reasoning_allowance(lv) for lv in ("low", "medium", "high", "max")]
    assert levels == sorted(levels) and levels[0] > 0
    assert reasoning_allowance("off") == reasoning_allowance("auto") == 0
    assert reasoning_allowance(None) == reasoning_allowance("unsupported") == 0


def test_estimate_cost_free_price_and_reasoning_billed_as_output() -> None:
    free = ModelEntry(name="f", base_url="", api_key_env="", upstream_model="f")
    assert estimate_cost(free, 10**6, 10**6, 10**6) == 0.0  # price 0 = free
    paid = ModelEntry(
        name="p", base_url="", api_key_env="", upstream_model="p",
        input_price_per_mtok=2.0, output_price_per_mtok=10.0,
        cached_input_price_per_mtok=0.1,  # cache is ignored
    )
    assert estimate_cost(paid, 1_000_000, 100_000, 100_000) == pytest.approx(2.0 + 2.0)
    assert estimate_cost(SimpleNamespace(), 1, 1) is None  # no price exposed


# ── rank ─────────────────────────────────────────────────────────────────────

EST = TurnEstimate(1000, 1000, 0)
GEN = TurnSignal("general", "medium")


def _c(name: str, price: float = 1.0, *, deployment: str = "cloud", enabled: bool = True, **kw: Any) -> Candidate:
    entry = ModelEntry(
        name=name, base_url="", api_key_env="", upstream_model=name,
        input_price_per_mtok=price, output_price_per_mtok=price, **kw,
    )
    return Candidate(entry, deployment, enabled)


def _names(ranking: list[Any]) -> list[str]:
    return [s.entry.name for s in survivors(ranking)]


def test_quality_unknown_is_neutral_never_zero() -> None:
    cands = [
        _c("none"),
        _c("partial", quality={"coding": 0.9, "writing": 0.7}),
        _c("zero", quality={"general": 0.0}),
        _c("exact", quality={"general": 0.8}),
    ]
    by = {s.entry.name: s for s in rank(cands, "balanced", GEN, EST)}
    assert by["none"].components["quality"] == 0.5
    assert by["partial"].components["quality"] == pytest.approx(0.8)  # declared average
    assert by["zero"].components["quality"] == 0.0  # declared zero is zero
    assert by["exact"].components["quality"] == 0.8  # present domain beats the average
    coding = {s.entry.name: s for s in rank(cands, "balanced", TurnSignal("coding", "medium"), EST)}
    assert coding["partial"].components["quality"] == 0.9


def test_cost_normalised_across_survivors() -> None:
    cands = [_c("cheap", 1.0), _c("mid", 3.0), _c("dear", 5.0)]
    by = {s.entry.name: s for s in rank(cands, "economy", GEN, EST)}
    assert by["cheap"].components["cost"] == 1.0
    assert by["dear"].components["cost"] == 0.0
    assert by["mid"].components["cost"] == pytest.approx(0.5)
    assert by["cheap"].est_cost == pytest.approx(estimate_cost(cands[0].entry, 1000, 1000))
    # equal costs do not discriminate
    same = rank([_c("a", 2.0), _c("b", 2.0)], "economy", GEN, EST)
    assert all(s.components["cost"] == 1.0 for s in same)


def test_cost_normalisation_ignores_discarded_candidates() -> None:
    cands = [_c("cheap", 1.0), _c("mid", 2.0), _c("huge", 1000.0, vision=False)]
    by = {s.entry.name: s for s in rank(cands, "economy", GEN, EST, allowed=lambda n: n != "huge")}
    assert by["huge"].discarded == "group_not_allowed"
    assert by["mid"].components["cost"] == 0.0  # the most expensive SURVIVOR


def test_policies_pick_by_their_weights() -> None:
    cheap_dumb = _c("cheap", 1.0, quality={"general": 0.2})
    dear_smart = _c("smart", 10.0, quality={"general": 0.95})
    assert _names(rank([cheap_dumb, dear_smart], "economy", GEN, EST))[0] == "cheap"
    assert _names(rank([cheap_dumb, dear_smart], "performance", GEN, EST))[0] == "smart"


def test_tie_break_by_name_and_deterministic() -> None:
    cands = [_c("zeta"), _c("alpha"), _c("mid")]
    first = _names(rank(cands, "balanced", GEN, EST))
    assert first == ["alpha", "mid", "zeta"]
    assert _names(rank(list(reversed(cands)), "balanced", GEN, EST)) == first


def test_hard_filters_discard_with_reason_and_rank_last() -> None:
    cands = [
        _c("ok", 5.0),
        _c("off", enabled=False),
        _c("norout", routing_enabled=False),
        _c("denied"),
        _c("blind"),
        _c("plain"),
        _c("tiny", context_window=500),
    ]
    cands += [_c("eyes", 9.0, vision=True, reasoning_levels=("low", "high"))]
    ranking = rank(
        cands, "balanced", GEN, EST,
        allowed=lambda n: n != "denied", needs_vision=True, reasoning="high",
    )
    reasons = {s.entry.name: s.discarded for s in ranking}
    assert reasons["off"] == "disabled"
    assert reasons["norout"] == "routing_disabled"
    assert reasons["denied"] == "group_not_allowed"
    assert reasons["blind"] == "no_vision"
    assert reasons["eyes"] is None
    assert _names(ranking) == ["eyes"]
    assert [s.entry.name for s in ranking][0] == "eyes"  # sobreviventes primeiro
    assert all(s.score == 0.0 and s.components == {} for s in ranking if s.discarded)

    # context: the estimate alone does not fit
    r = {s.entry.name: s.discarded for s in rank(
        [_c("tiny", context_window=500), _c("big", context_window=100000), _c("unknown")],
        "balanced", GEN, EST)}
    assert r == {"tiny": "context_too_small", "big": None, "unknown": None}  # 0 = desconhecida


def test_reasoning_filter_only_for_explicit_levels() -> None:
    cands = [_c("plain"), _c("thinker", reasoning_levels=("medium",))]
    for level in ("low", "medium", "high", "max"):
        ranking = rank(cands, "balanced", GEN, EST, reasoning=level)
        assert _names(ranking) == ["thinker"]
        assert {s.entry.name: s.discarded for s in ranking}["plain"] == "no_reasoning"
    for level in (None, "auto", "off"):
        assert len(_names(rank(cands, "balanced", GEN, EST, reasoning=level))) == 2


def test_reasoning_cost_only_charged_to_reasoning_models() -> None:
    cands = [_c("plain", 1.0), _c("thinker", 1.0, reasoning_levels=("high",))]
    est = TurnEstimate(1000, 1000, 8192)
    by = {s.entry.name: s for s in rank(cands, "economy", GEN, est)}
    assert by["thinker"].est_cost > by["plain"].est_cost


def test_local_policy_keeps_only_local_and_fails_closed() -> None:
    cands = [
        _c("cloud", 0.0, deployment="cloud", quality={"general": 1.0}),
        _c("priv", 0.0, deployment="private"),
        _c("llama", 0.0, deployment="local"),
    ]
    assert _names(rank(cands, "local", GEN, EST)) == ["llama"]
    assert _names(rank(cands, "local_only", GEN, EST)) == ["llama"]
    cloud_only = [c for c in cands if c.deployment != "local"]
    assert rank(cloud_only, "local", GEN, EST) == []  # vazio ⇒ 503, nunca cloud
    # local but discarded by another hard filter (vision) also closes
    assert rank([_c("llama", deployment="local")], "local", GEN, EST, needs_vision=True) == []


def test_unknown_policy_is_error() -> None:
    with pytest.raises(ValueError):
        rank([_c("a")], "turbo", GEN, EST)


# ── integration: proxy ────────────────────────────────────────────────────────


def _set(store: PlatformStore, name: str, **cols: Any) -> None:
    """Updates NAIE columns of an already-created model (JSON where it fits)."""
    for key, val in cols.items():
        if isinstance(val, (list, dict)):
            val = json.dumps(val)
        store._conn.execute(f"UPDATE models SET {key} = ? WHERE name = ?", (val, name))
    store._conn.commit()


def _tiered(
    tmp_path: Path,
    upstream: _ScriptedUpstream | None = None,
    **kw: Any,
) -> SimpleNamespace:
    """cheap (cheap, low quality) · smart (expensive, high quality) ·
    mid (middle). None pinned in a strategy, no router_config."""
    p = _llm_platform(
        tmp_path,
        models=[
            {"name": "cheap", "input_price": 1.0, "output_price": 1.0},
            {"name": "mid", "input_price": 5.0, "output_price": 5.0},
            {"name": "smart", "input_price": 30.0, "output_price": 30.0, "default": True},
        ],
        upstream=upstream,
        **kw,
    )
    _set(p.store, "cheap", quality={"general": 0.3, "coding": 0.3})
    _set(p.store, "mid", quality={"general": 0.6, "coding": 0.6})
    _set(p.store, "smart", quality={"general": 0.95, "coding": 0.95})
    return p


def _used(upstream: _ScriptedUpstream) -> list[str]:
    return [c["model"] for c in upstream.calls]


async def test_unpinned_strategy_picks_by_policy_with_fallback(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream(
        [
            {"status": 500, "json": {"error": "boom"}},
            {"status": 500, "json": {"error": "boom"}},  # primary + retry on the same model
            {"status": 200, "json": _UPSTREAM_OK},
        ]
    )
    p = _tiered(tmp_path, upstream)

    resp = await _chat(p, {"model": "strategy:economy", "messages": _msgs("oi")})

    assert resp.status_code == 200
    # economy: cheap wins; the next eligible (mid) is the fallback
    assert _used(upstream) == ["cheap", "cheap", "mid"]  # retry on the same model before the fallback
    rec = p.quota.reconciled[0]
    assert rec["model"] == "mid" and rec["strategy"] == "economy"


async def test_unpinned_performance_picks_quality(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(tmp_path, upstream)
    resp = await _chat(p, {"model": "strategy:performance", "messages": _msgs("oi")})
    assert resp.status_code == 200 and _used(upstream) == ["smart"]
    assert p.quota.reconciled[0]["strategy"] == "performance"


async def test_fallback_respects_allow_fallback(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 500, "json": {"error": "boom"}}])
    p = _tiered(tmp_path, upstream)
    _set(p.store, "mid", allow_fallback=0)
    _set(p.store, "smart", allow_fallback=0)
    resp = await _chat(p, {"model": "strategy:economy", "messages": _msgs("oi")})
    assert resp.status_code == 500 and _used(upstream) == ["cheap", "cheap"]  # only the retry; nobody eligible as fallback


async def test_pinned_strategy_unchanged(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(tmp_path, upstream)
    p.store.set_strategy("economy", "smart", None)  # pinned ≠ what the ranking would give
    resp = await _chat(p, {"model": "strategy:economy", "messages": _msgs("oi")})
    assert resp.status_code == 200 and _used(upstream) == ["smart"]
    # broken row is still 503 (does not fall to the policy)
    p.store.set_strategy("balanced", "ghost", None)
    resp = await _chat(p, {"model": "strategy:balanced", "messages": _msgs("oi")})
    assert resp.status_code == 503
    assert json.loads(resp.body)["error"]["code"] == "strategy_unconfigured"


async def test_unpinned_strategy_without_candidates_is_503(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(tmp_path, upstream)
    for name in ("cheap", "mid", "smart"):
        _set(p.store, name, routing_enabled=0)
    resp = await _chat(p, {"model": "strategy:performance", "messages": _msgs("oi")})
    assert resp.status_code == 503
    assert json.loads(resp.body)["error"]["code"] == "strategy_unconfigured"
    assert upstream.calls == [] and p.quota.reserved == []


async def test_unpinned_strategy_skips_group_denied_models(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(tmp_path, upstream, plan_flags={"models": ["mid", "smart"]})
    resp = await _chat(p, {"model": "strategy:economy", "messages": _msgs("oi")})
    assert resp.status_code == 200 and _used(upstream) == ["mid"]  # not 403


async def test_reasoning_request_filters_unpinned_candidates(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(tmp_path, upstream)
    _set(p.store, "smart", reasoning_levels=["low", "high"])
    req = _LLMRequest(p, {"model": "strategy:economy", "messages": _msgs("oi")})
    req.headers["x-nexus-reasoning"] = "high"
    resp = await chat_completions(req)
    assert resp.status_code == 200 and _used(upstream) == ["smart"]  # only it reasons


async def test_local_only_alias_pinned_and_unpinned(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(tmp_path, upstream)
    box = _add_provider(p.store, "box", local=True)
    _set(p.store, "mid", provider_id=box["id"])

    resp = await _chat(p, {"model": "strategy:local_only", "messages": _msgs("oi")})
    assert resp.status_code == 200 and _used(upstream) == ["mid"]  # no row: local ranking
    assert p.quota.reconciled[-1]["strategy"] == "local"  # canonical label

    p.store.set_strategy("local", "mid", None)  # fixado via alias
    resp = await _chat(p, {"model": "strategy:local_only", "messages": _msgs("oi")})
    assert resp.status_code == 200 and _used(upstream) == ["mid", "mid"]


async def test_local_never_picks_cloud_even_when_only_option(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(tmp_path, upstream)  # tudo cloud
    for alias in ("strategy:local", "strategy:local_only"):
        resp = await _chat(p, {"model": alias, "messages": _msgs("oi")})
        assert resp.status_code == 503
        err = json.loads(resp.body)["error"]
        assert err["code"] == "strategy_unconfigured"
        assert "no local model is available" in err["message"]
    assert upstream.calls == [] and p.quota.reserved == []


async def test_local_unpinned_has_only_local_fallback(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream(
        [
            {"status": 500, "json": {"error": "boom"}},
            {"status": 500, "json": {"error": "boom"}},  # primary + retry on the same model
            {"status": 200, "json": _UPSTREAM_OK},
        ]
    )
    p = _tiered(tmp_path, upstream)
    box = _add_provider(p.store, "box", local=True)
    _set(p.store, "cheap", provider_id=box["id"])
    _set(p.store, "smart", provider_id=box["id"])  # mid fica cloud
    resp = await _chat(p, {"model": "strategy:local", "messages": _msgs("oi")})
    assert resp.status_code == 200
    assert _used(upstream) == ["cheap", "cheap", "smart"]  # nunca mid (cloud)


async def test_automatic_without_router_config_tiers_by_complexity(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(tmp_path, upstream)
    code = _msgs("revise ```py\ndef f(): pass\n```")
    for body in (
        {"messages": _msgs("oi")},
        {"model": "auto", "messages": _msgs("oi")},
        {"model": "strategy:automatic", "messages": _msgs("oi")},
    ):
        assert (await _chat(p, body)).status_code == 200
    assert _used(upstream) == ["cheap"] * 3  # simple → economy
    assert (await _chat(p, {"model": "auto", "messages": code})).status_code == 200
    assert _used(upstream)[-1] == "smart"  # complex → performance
    assert p.quota.reconciled[-1]["strategy"] == "automatic"  # the usual label
    # medium → balanced
    resp = await _chat(p, {"messages": _msgs("a" * 700)})
    assert resp.status_code == 200
    assert _used(upstream)[-1] == "mid"  # balanced: melhor qualidade/custo


async def test_automatic_legacy_router_wins_when_configured(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(
        tmp_path,
        upstream,
        router=RouterPayload(default_model="mid", complex_enabled=True, complex_model="cheap"),
    )
    await _chat(p, {"messages": _msgs("oi")})
    await _chat(p, {"messages": _msgs("analise ```x```")})
    assert _used(upstream) == ["mid", "cheap"]  # admin's decision, not the policy's


async def test_automatic_policy_keeps_router_fallback_and_group_gate(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream(
        [
            {"status": 500, "json": {"error": "boom"}},
            {"status": 500, "json": {"error": "boom"}},  # primary + retry on the same model
            {"status": 200, "json": _UPSTREAM_OK},
        ]
    )
    p = _tiered(tmp_path, upstream, plan_flags={"models": ["mid", "smart"]})
    # no default: only fallback_model in router_config does not activate legacy
    p.store.set_router_config(
        default_model=None, fallback_model="smart", complex_enabled=False, complex_model=None
    )
    resp = await _chat(p, {"messages": _msgs("oi")})
    assert resp.status_code == 200
    assert _used(upstream) == ["mid", "mid", "smart"]  # cheap denied; admin's fallback


async def test_automatic_vision_turn_only_picks_vision_models(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _tiered(tmp_path, upstream)
    img = [{"role": "user", "content": [
        {"type": "text", "text": "isto?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]}]
    resp = await _chat(p, {"messages": img})
    assert resp.status_code == 422  # none with vision
    _set(p.store, "mid", vision=1)
    resp = await _chat(p, {"messages": img})
    assert resp.status_code == 200 and _used(upstream) == ["mid"]
    # strategy without a pinned model: no vision available is 422, not 503
    _set(p.store, "mid", vision=0)
    resp = await _chat(p, {"model": "strategy:economy", "messages": img})
    assert resp.status_code == 422
    assert json.loads(resp.body)["error"]["code"] == "vision_unavailable"


async def test_cost_header_non_streaming_and_streaming(tmp_path: Path) -> None:
    msgs = _msgs("oi")
    upstream = _ScriptedUpstream(
        [
            {"status": 200, "json": _UPSTREAM_OK},
            {"sse": _sse({"choices": [{"delta": {"content": "x"}}],
                          "usage": {"prompt_tokens": 1, "completion_tokens": 1}})},
        ]
    )
    p = _tiered(tmp_path, upstream)
    expected = estimate_cost(
        ModelEntry(name="x", base_url="", api_key_env="", upstream_model="x",
                   input_price_per_mtok=1.0, output_price_per_mtok=1.0),
        estimate_input_tokens(msgs),
        estimate_output_tokens("simple"),
    )

    resp = await _chat(p, {"model": "cheap", "messages": msgs})
    assert resp.headers[COST_HEADER] == f"{expected:.6f}"
    assert re.fullmatch(r"\d+\.\d{6}", resp.headers[COST_HEADER])

    resp = await _chat(p, {"model": "cheap", "stream": True, "messages": msgs})
    assert resp.headers[COST_HEADER] == f"{expected:.6f}"
    async for _ in resp.body_iterator:
        pass


async def test_cost_header_reflects_model_that_served_after_fallback(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream(
        [
            {"status": 500, "json": {"error": "boom"}},
            {"status": 500, "json": {"error": "boom"}},  # primary + retry on the same model
            {"status": 200, "json": _UPSTREAM_OK},
        ]
    )
    p = _tiered(tmp_path, upstream)
    resp = await _chat(p, {"model": "strategy:economy", "messages": _msgs("oi")})
    assert _used(upstream) == ["cheap", "cheap", "mid"]
    msgs = _msgs("oi")
    mid = ModelEntry(name="m", base_url="", api_key_env="", upstream_model="m",
                     input_price_per_mtok=5.0, output_price_per_mtok=5.0)
    expected = estimate_cost(mid, estimate_input_tokens(msgs), estimate_output_tokens("simple"))
    assert resp.headers[COST_HEADER] == f"{expected:.6f}"


async def test_cost_header_free_model_is_zero(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    p = _llm_platform(
        tmp_path,
        models=[{"name": "free", "input_price": 0.0, "output_price": 0.0, "default": True}],
        upstream=upstream,
    )
    resp = await _chat(p, {"model": "free", "messages": _msgs("oi")})
    assert resp.headers[COST_HEADER] == "0.000000"


# ── integration: strategies endpoint ──────────────────────────────────────


def _admin_view(p: SimpleNamespace, tmp_path: Path) -> dict[str, dict[str, Any]]:
    request = _request(p.store, _config(tmp_path / "cfg"))
    return {s["id"]: s for s in routes_models.get_strategies(request)["strategies"]}


def test_strategies_endpoint_modes(tmp_path: Path) -> None:
    p = _tiered(tmp_path)
    view = _admin_view(p, tmp_path)
    assert "mode" not in view["automatic"]  # automatic segue o /admin/router
    for sid in ("economy", "balanced", "performance"):
        assert view[sid]["mode"] == "policy", sid
    assert view["economy"]["preview_model"] == "cheap"
    assert view["performance"]["preview_model"] == "smart"
    assert view["local"]["mode"] == "unconfigured" and "preview_model" not in view["local"]

    p.store.set_strategy("economy", "mid", None)
    view = _admin_view(p, tmp_path)
    assert view["economy"]["mode"] == "pinned" and "preview_model" not in view["economy"]

    p.store.set_strategy("balanced", "ghost", None)  # linha quebrada
    assert _admin_view(p, tmp_path)["balanced"]["mode"] == "unconfigured"

    box = _add_provider(p.store, "box", local=True)
    _set(p.store, "cheap", provider_id=box["id"])
    view = _admin_view(p, tmp_path)
    assert view["local"]["mode"] == "policy" and view["local"]["preview_model"] == "cheap"

    for name in ("cheap", "mid", "smart"):
        _set(p.store, name, enabled=0)
    view = _admin_view(p, tmp_path)
    assert view["performance"]["mode"] == "unconfigured"
    assert view["local"]["mode"] == "unconfigured"


def test_strategies_put_response_carries_mode(tmp_path: Path) -> None:
    p = _tiered(tmp_path)
    request = _request(p.store, _config(tmp_path / "cfg"))
    out = routes_models.put_strategy("economy", routes_models.StrategyPayload(model="cheap"), request)
    assert out["mode"] == "pinned"


def test_classify_turn_ignores_the_agent_system_prompt():
    """Found live: the agent's system prompt (~9k chars) made every turn
    become 'advanced'. Only the conversation counts; the same request with or without a system must
    classify the same."""
    from nexus_platform_server.policies import classify_turn

    user = {"role": "user", "content": "Responda apenas: ok"}
    system = {"role": "system", "content": "Você é um agente. " * 600}
    assert classify_turn([system, user]).tier == "simple"
    assert classify_turn([system, user]) == classify_turn([user])
    # a truly complex request stays complex, with or without a system
    hard = {"role": "user", "content": "Analise e compare estas duas arquiteturas passo a passo:\n```py\nclass A: ...\n```"}
    assert classify_turn([system, hard]).tier in ("complex", "advanced")


def test_rank_tie_prefers_catalog_default_over_alphabetical():
    """Found live: without price/quality everything ties and "GLM" beat the default
    "GLM-Flash" only by alphabetical order. On a tie the default model wins."""
    cands = [_c("GLM", 0.0), _c("GLM-Flash", 0.0, default=True)]
    for policy in ("economy", "balanced", "performance"):
        assert _names(rank(cands, policy, GEN, EST))[0] == "GLM-Flash"
    # with no declared default, the tiebreak stays the name (deterministic)
    assert _names(rank([_c("B", 0.0), _c("A", 0.0)], "economy", GEN, EST))[0] == "A"
    # the default does NOT win when there is a real price difference
    cheap = _c("cheap", 0.1)
    assert _names(rank([_c("GLM-Flash", 5.0, default=True), cheap], "economy", GEN, EST))[0] == "cheap"


def test_legacy_router_ignores_agent_system_prompt() -> None:
    """The legacy router (complex×default) must not count the agent's system
    prompt: it exceeds 2000 chars on every turn and used to send "olá" to the complex
    model."""
    from nexus_platform_server.llm_proxy import route_is_complex

    system = {"role": "system", "content": "regra do agente. " * 400}
    assert len(system["content"]) > 2000
    assert not route_is_complex([system, {"role": "user", "content": "olá"}])
    assert not route_is_complex(
        [{"role": "developer", "content": "x" * 5000}, {"role": "user", "content": "oi"}]
    )
    # a real request is still complex
    assert route_is_complex(
        [system, {"role": "user", "content": "refatore ```def f(): pass```"}]
    )
    assert route_is_complex([{"role": "user", "content": "y" * 2500}])


# ── the window: current speech (+ short context only in a continuation) ─────────────


def _heavy_history() -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": "s" * 3000},
        {"role": "user", "content": "analise ```def f(): pass``` e compare as abordagens"},
        {"role": "assistant", "content": "x" * 2500},
        {"role": "user", "content": "refatore a/b.py e escreva os testes"},
        {"role": "assistant", "content": "feito"},
    ]


def _platform(classifier: Any = None) -> Any:
    return SimpleNamespace(config=SimpleNamespace(classifier=classifier))


def test_full_request_is_judged_alone_not_with_the_history() -> None:
    """Full request after a heavy conversation: only it counts."""
    from nexus_platform_server.llm_proxy import _classify

    hist = _heavy_history()
    ask = "Me explique em duas frases o que é um índice de banco de dados, por favor."
    assert len(ask) > 60
    assert _classify(_platform(), [*hist, {"role": "user", "content": ask}]).tier == "simple"
    heavy = _classify(
        _platform(), [*hist, {"role": "user", "content": "compare ```def f(): pass``` e analise"}]
    ).tier
    assert heavy in ("complex", "advanced")


def test_short_follow_up_inherits_the_previous_request_context() -> None:
    """"sim" right after a heavy request inherits the context: the window includes the
    user's previous speech and a summary of the reply."""
    from nexus_platform_server.llm_proxy import _classify

    msgs = [
        {"role": "user", "content": "compare ```def f(): pass``` e analise a arquitetura"},
        {"role": "assistant", "content": "Posso migrar o módulo. Confirma?"},
        {"role": "user", "content": "sim"},
    ]
    assert _classify(_platform(), msgs).tier in ("complex", "advanced")
    # without the context (only "sim") it would be simple: proves the context is what weighed
    assert _classify(_platform(), [{"role": "user", "content": "sim"}]).tier == "simple"


def test_legacy_router_picks_complex_model_by_the_configured_classifier() -> None:
    from nexus_platform_server import llm_proxy

    class _Store:
        @staticmethod
        def get_router_config() -> dict[str, Any]:
            return {
                "complex_enabled": True,
                "complex_model": "big",
                "default_model": "small",
            }

    platform = SimpleNamespace(
        store=_Store(), config=SimpleNamespace(classifier=None)
    )
    pick = llm_proxy._route_model_name
    long_hist = _heavy_history()
    assert pick(platform, None, [*long_hist, {"role": "user", "content": "olá, tudo bem com você hoje?"}]) == "small"
    assert pick(platform, "auto", [{"role": "user", "content": "compare ```x``` e analise"}]) == "big"
    assert pick(platform, "explicit-model", []) == "explicit-model"


def test_heuristic_opinion_is_recorded_when_the_model_is_served() -> None:
    from nexus_platform_server import classifier as C
    from nexus_platform_server.config import ClassifierConfig

    class _Fake:
        name = "onnx"
        version = "fake-1"

        def classify(self, text: str, *, context: Any) -> Any:
            return C.ClassifierResult("simple", None, 0.1, C.SOURCE_ONNX, "fake-1", 0.1)

    rt = C.ClassifierRuntime(ClassifierConfig())
    rt.served = _Fake()  # type: ignore[assignment]
    msgs = [{"role": "user", "content": "compare ```x``` e analise a arquitetura"}]
    res = rt.classify(msgs)
    assert res.tier == "simple"  # what was served rules
    other = rt.shadow_result(msgs)
    assert other is not None and other[0] in ("complex", "advanced")  # the heuristic disagrees


# ── "escreva/write" + programming term is code, not text ───────────────


@pytest.mark.parametrize(
    "text",
    [
        "Escreva um script Python que leia um CSV e some a coluna valor.",
        "Write a Python script that reads a CSV and sums the value column.",
        "Escribe un script en Python que lea un CSV y sume la columna valor.",
        "Escreva uma consulta SQL que liste os clientes ativos",
        "Escribe una función que ordene una lista",
    ],
)
def test_writing_verb_with_programming_term_is_coding(text):
    assert classify_turn([{"role": "user", "content": text}]).domain == "coding"


@pytest.mark.parametrize(
    "text",
    ["Escreva um e-mail curto agradecendo a reunião.", "Write a short thank-you note", "Resuma este texto"],
)
def test_plain_writing_stays_writing(text):
    assert classify_turn([{"role": "user", "content": text}]).domain == "writing"
