# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""NAIE phase 3 (gateway): session affinity (3.1) and escalation ladder (3.2).

- pure planner (escalation.plan_attempts): ladder order, limits, no
  repetition, local fail-closed, 4xx without retry, escalation reasoning level;
- store (session_routing_state) and config ([routing] max_total_attempts);
- proxy: affinity (tool loop, tier ratchet, reset after 2 failures,
  ineligible model, no header, isolation) and the ladder with injected failures.

Hermetic, like test_naie_policies: real store in tmp_path and MockTransport
upstream (fake_llm/conftest bring up a real uvicorn and do not inject failure
per model — here the failure is by upstream model NAME)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from nexus_platform_server.config import ModelEntry, PlatformConfig
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.escalation import (
    ESCALATION,
    FALLBACK,
    PRIMARY,
    SAME_MODEL_RETRY,
    escalated_reasoning,
    plan_attempts,
    retriable_failure,
)
from nexus_platform_server.llm_proxy import (
    ATTEMPTS_HEADER,
    DOMAIN_HEADER,
    ROUTE_SOURCE_HEADER,
    TIER_HEADER,
    chat_completions,
)
from test_models_router import (
    _UPSTREAM_OK,
    RouterPayload,
    _llm_platform,
    _LLMRequest,
)
from test_models_v2 import _add_provider


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")


# ── planejador (unit) ────────────────────────────────────────────────────────


def _m(name: str, levels: tuple[str, ...] = (), allow_fallback: bool = True) -> ModelEntry:
    return ModelEntry(
        name=name, base_url="http://x", api_key_env="", upstream_model=name,
        reasoning_levels=levels, allow_fallback=allow_fallback,
    )


def _plan(*args: Any, **kw: Any) -> list[tuple[str, str]]:
    return [(a.entry.name, a.kind) for a in plan_attempts(*args, **kw)]


def test_ladder_order() -> None:
    plan = _plan(_m("p"), _m("f"), [_m("s")], None)
    assert plan == [
        ("p", PRIMARY), ("p", SAME_MODEL_RETRY), ("f", FALLBACK), ("s", ESCALATION)
    ]


def test_ladder_without_fallback_or_candidates() -> None:
    assert _plan(_m("p"), None, [], None) == [("p", PRIMARY), ("p", SAME_MODEL_RETRY)]
    assert _plan(_m("p"), None, [_m("s")], None) == [
        ("p", PRIMARY), ("p", SAME_MODEL_RETRY), ("s", ESCALATION)
    ]


@pytest.mark.parametrize("limit,expected", [(1, 1), (2, 2), (3, 3), (4, 4), (8, 4)])
def test_total_never_exceeds_max(limit: int, expected: int) -> None:
    plan = plan_attempts(_m("p"), _m("f"), [_m("s"), _m("t")], None, max_total=limit)
    assert len(plan) == expected
    assert plan[0].kind == PRIMARY


def test_max_total_below_one_still_has_primary() -> None:
    assert _plan(_m("p"), _m("f"), [_m("s")], None, max_total=0) == [("p", PRIMARY)]


def test_no_model_repeats_except_single_retry() -> None:
    # fallback == primary and candidates repeating primary/fallback
    plan = _plan(_m("p"), _m("p"), [_m("p"), _m("f2"), _m("s")], None)
    assert plan == [("p", PRIMARY), ("p", SAME_MODEL_RETRY), ("f2", ESCALATION)]
    plan = _plan(_m("p"), _m("f"), [_m("p"), _m("f"), _m("s")], None)
    names = [n for n, _ in plan]
    assert names == ["p", "p", "f", "s"] and names.count("p") == 2
    assert sum(1 for _, k in plan if k == SAME_MODEL_RETRY) == 1


def test_allow_fallback_false_never_planned_as_fallback_or_escalation() -> None:
    plan = _plan(_m("p"), _m("f", allow_fallback=False), [_m("s", allow_fallback=False)], None)
    assert plan == [("p", PRIMARY), ("p", SAME_MODEL_RETRY)]


def test_local_only_is_fail_closed() -> None:
    local = {"p", "l2"}

    def is_local(e: ModelEntry) -> bool:
        return e.name in local

    kw = {"local_only": True, "is_local": is_local}
    # fallback and cloud candidates drop; escalation only from local candidates
    plan = _plan(_m("p"), _m("cloud"), [_m("cloud2"), _m("l2")], None, **kw)
    assert plan == [("p", PRIMARY), ("p", SAME_MODEL_RETRY), ("l2", ESCALATION)]
    # no local candidate: no escalation (never cloud)
    plan = _plan(_m("p"), _m("cloud"), [_m("cloud2")], None, **kw)
    assert plan == [("p", PRIMARY), ("p", SAME_MODEL_RETRY)]
    # non-local primary in a local strategy: nothing to execute
    assert _plan(_m("cloud"), None, [_m("l2")], None, **kw) == []
    # without is_local nothing counts as local
    assert _plan(_m("p"), None, [], None, local_only=True) == []


@pytest.mark.parametrize("status", [None, 500, 502, 503, 429])
def test_retriable_failures(status: int | None) -> None:
    assert retriable_failure(status) is True


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
def test_4xx_never_retries(status: int) -> None:
    assert retriable_failure(status) is False


def test_escalated_reasoning() -> None:
    full = _m("s", ("low", "medium", "high", "max"))
    assert escalated_reasoning("low", full) == "medium"
    assert escalated_reasoning("high", full) == "max"
    assert escalated_reasoning("max", full) is None  # already at the ceiling
    assert escalated_reasoning("off", full) == "low"
    assert escalated_reasoning(None, full) == "high"  # base presumida: medium
    assert escalated_reasoning("auto", full) == "high"
    capped = _m("c", ("low", "medium"))
    assert escalated_reasoning("low", capped) == "medium"
    assert escalated_reasoning("medium", capped) is None  # never above its maximum
    assert escalated_reasoning("low", _m("plain")) is None  # no reasoning


def test_plan_carries_reasoning_override_only_on_escalation() -> None:
    plan = plan_attempts(
        _m("p", ("low", "high")), _m("f"), [_m("s", ("low", "medium", "high"))], "low"
    )
    assert [a.reasoning_override for a in plan] == [None, None, None, "medium"]


# ── store / migration / config ────────────────────────────────────────────────


def test_session_routing_store_roundtrip(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    assert store.get_session_routing("u1", "s1", "auto") is None
    store.upsert_session_routing(
        "u1", "s1", "auto", selected_model="a", fallback_model="b", tier="simple",
        domain="general", effective_policy="economy", effective_reasoning="auto",
    )
    row = store.get_session_routing("u1", "s1", "auto")
    assert row is not None
    assert (row["selected_model"], row["fallback_model"], row["tier"]) == ("a", "b", "simple")
    assert row["fail_count"] == 0 and row["updated_at"]
    store.upsert_session_routing("u1", "s1", "auto", selected_model="c", fail_count=1)
    row = store.get_session_routing("u1", "s1", "auto")
    assert row["selected_model"] == "c" and row["fail_count"] == 1 and row["fallback_model"] is None
    # distinct request keys are distinct rows
    store.upsert_session_routing("u1", "s1", "strategy:economy", selected_model="z")
    store.upsert_session_routing("u2", "s1", "auto", selected_model="y")
    assert store.clear_session_routing("u1", "s1", "auto") == 1
    assert store.get_session_routing("u1", "s1", "strategy:economy") is not None
    assert store.clear_session_routing("u1", "s1") == 1  # all the keys of the session
    assert store.get_session_routing("u2", "s1", "auto") is not None  # other user untouched


def test_session_routing_migration_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "platform.db"
    PlatformStore(db)
    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE session_routing_state")  # database prior to phase 3
    conn.commit()
    conn.close()
    store = PlatformStore(db)  # recria
    PlatformStore(db)  # and running again is a no-op
    store.upsert_session_routing("u", "s", "auto", selected_model="m")
    assert store.get_session_routing("u", "s", "auto")["selected_model"] == "m"


@pytest.mark.parametrize(
    "toml,expected",
    [
        ("", 4),
        ("[routing]\nmax_total_attempts = 6\n", 6),
        ("[routing]\nmax_total_attempts = 99\n", 8),
        ("[routing]\nmax_total_attempts = 0\n", 1),
        ("[routing]\nmax_total_attempts = -3\n", 1),
        ('[routing]\nmax_total_attempts = "abc"\n', 4),
        ("[routing]\nmax_total_attempts = true\n", 4),
    ],
)
def test_config_max_total_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, toml: str, expected: int
) -> None:
    (tmp_path / "platform.toml").write_text(toml, encoding="utf-8")
    monkeypatch.setenv("NEXUS_PLATFORM_HOME", str(tmp_path))
    assert PlatformConfig.load().max_total_attempts == expected


# ── upstream with failure injected per model ───────────────────────────────────


class _Up:
    """MockTransport upstream: `dead` = upstream models that ALWAYS fail
    (status in `dead_status`); `flaky` = model → how many of the first calls
    fail. Records the whole body of each call."""

    def __init__(
        self,
        dead: tuple[str, ...] = (),
        flaky: dict[str, int] | None = None,
        status: int = 500,
    ) -> None:
        self.dead = set(dead)
        self.flaky = dict(flaky or {})
        self.status = status
        self.bodies: list[dict[str, Any]] = []

    @property
    def models(self) -> list[str]:
        return [b["model"] for b in self.bodies]

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        model = body["model"]
        failing = model in self.dead
        if self.flaky.get(model, 0) > 0:
            self.flaky[model] -= 1
            failing = True
        if failing:
            if self.status == 0:
                raise httpx.ConnectError("boom", request=request)
            return httpx.Response(self.status, json={"error": "boom"})
        if body.get("stream"):

            async def gen():
                yield (
                    b'data: {"choices":[{"delta":{"content":"x"}}],'
                    b'"usage":{"prompt_tokens":1,"completion_tokens":1}}\n\n'
                )
                yield b"data: [DONE]\n\n"

            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=gen())
        return httpx.Response(200, json=_UPSTREAM_OK)


def _set(store: PlatformStore, name: str, **cols: Any) -> None:
    for key, val in cols.items():
        if isinstance(val, (list, dict)):
            val = json.dumps(val)
        store._conn.execute(f"UPDATE models SET {key} = ? WHERE name = ?", (val, name))
    store._conn.commit()


def _tiered(tmp_path: Path, up: _Up, **kw: Any) -> SimpleNamespace:
    """cheap (economy) · mid · smart (performance); without router_config ⇒ `auto`
    classifies the turn and the tier picks the policy."""
    p = _llm_platform(
        tmp_path,
        models=[
            {"name": "cheap", "input_price": 1.0, "output_price": 1.0},
            {"name": "mid", "input_price": 5.0, "output_price": 5.0},
            {"name": "smart", "input_price": 30.0, "output_price": 30.0, "default": True},
        ],
        upstream=up,
        **kw,
    )
    _set(p.store, "cheap", quality={"general": 0.3, "coding": 0.3})
    _set(p.store, "mid", quality={"general": 0.6, "coding": 0.6})
    _set(p.store, "smart", quality={"general": 0.95, "coding": 0.95})
    return p


SIMPLE = [{"role": "user", "content": "oi"}]
COMPLEX = [{"role": "user", "content": "analise ```x```"}]
TOOL_LOOP = [
    *COMPLEX,
    {"role": "assistant", "content": None, "tool_calls": [{"id": "c1"}]},
    {"role": "tool", "tool_call_id": "c1", "content": "ok"},
]


async def _call(
    p: SimpleNamespace,
    messages: list[dict[str, Any]],
    *,
    model: str | None = "auto",
    session: str | None = "s1",
    token: str = "tok-1",
    reasoning: str | None = None,
    stream: bool = False,
):
    body: dict[str, Any] = {"messages": messages}
    if model is not None:
        body["model"] = model
    if stream:
        body["stream"] = True
    req = _LLMRequest(p, body, token=token)
    if session is not None:
        req.headers["x-nexus-session-id"] = session
    if reasoning is not None:
        req.headers["x-nexus-reasoning"] = reasoning
    resp = await chat_completions(req)
    if stream and resp.status_code == 200:
        async for _ in resp.body_iterator:
            pass
    return resp


def _source(resp: Any) -> str:
    return resp.headers[ROUTE_SOURCE_HEADER]


# ── 3.1 session affinity ──────────────────────────────────────────────────


async def test_tool_loop_reuses_stored_model(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    r1 = await _call(p, SIMPLE)
    assert up.models == ["cheap"] and _source(r1) == "classified"
    # the tool loop carries "complex" content, but the model does not change
    r2 = await _call(p, TOOL_LOOP)
    assert up.models == ["cheap", "cheap"] and _source(r2) == "affinity"
    row = p.store.get_session_routing("u1", "s1", "auto")
    assert row["selected_model"] == "cheap" and row["tier"] == "simple"
    # without affinity the same request would go to the strong model
    r3 = await _call(p, TOOL_LOOP, session="outra")
    assert up.models[-1] == "smart" and _source(r3) == "classified"


async def test_fresh_message_ratchets_up_and_never_down(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    assert _source(await _call(p, SIMPLE)) == "classified"  # cheap, tier simple
    r = await _call(p, COMPLEX)  # tier rose ⇒ escalates and records
    assert up.models[-1] == "smart" and _source(r) == "classified"
    row = p.store.get_session_routing("u1", "s1", "auto")
    assert row["selected_model"] == "smart" and row["tier"] == "complex"
    r = await _call(p, SIMPLE)  # lower tier ⇒ keeps (no downgrade)
    assert up.models[-1] == "smart" and _source(r) == "affinity"
    r = await _call(p, COMPLEX)  # same tier ⇒ keeps
    assert up.models[-1] == "smart" and _source(r) == "affinity"
    assert p.store.get_session_routing("u1", "s1", "auto")["tier"] == "complex"


async def test_two_consecutive_failures_reset_the_row(tmp_path: Path) -> None:
    up = _Up(dead=("cheap",))
    p = _tiered(tmp_path, up)
    store = p.store
    r = await _call(p, SIMPLE)  # cheap, cheap(retry), mid (fallback)
    assert up.models == ["cheap", "cheap", "mid"] and r.status_code == 200
    assert store.get_session_routing("u1", "s1", "auto")["fail_count"] == 1
    r = await _call(p, SIMPLE)  # still affinity: 1 failure does not discard
    assert _source(r) == "affinity"
    row = store.get_session_routing("u1", "s1", "auto")
    assert row["selected_model"] == "cheap" and row["fail_count"] == 2
    up.dead.clear()  # the model came back — but the row is already gone
    r = await _call(p, SIMPLE)
    assert _source(r) == "classified"
    assert store.get_session_routing("u1", "s1", "auto")["fail_count"] == 0
    # a clean success of the primary resets the count on following turns
    assert _source(await _call(p, SIMPLE)) == "affinity"


async def test_clean_primary_success_resets_fail_count(tmp_path: Path) -> None:
    up = _Up(flaky={"cheap": 2})  # primeiro turno: cheap falha 2x ⇒ fallback
    p = _tiered(tmp_path, up)
    await _call(p, SIMPLE)
    assert p.store.get_session_routing("u1", "s1", "auto")["fail_count"] == 1
    await _call(p, SIMPLE)  # cheap healthy on the first try
    assert p.store.get_session_routing("u1", "s1", "auto")["fail_count"] == 0


@pytest.mark.parametrize("column", ["enabled", "routing_enabled"])
async def test_ineligible_stored_model_is_dropped(tmp_path: Path, column: str) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    await _call(p, SIMPLE)
    assert up.models == ["cheap"]
    _set(p.store, "cheap", **{column: 0})
    r = await _call(p, SIMPLE)
    assert _source(r) == "classified" and up.models[-1] == "mid"
    assert p.store.get_session_routing("u1", "s1", "auto")["selected_model"] == "mid"


async def test_group_gate_and_vision_drop_stored_model(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    _set(p.store, "mid", vision=1)
    await _call(p, SIMPLE)
    assert up.models == ["cheap"]
    image = [{"role": "user", "content": [
        {"type": "text", "text": "oi"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
    ]}]
    r = await _call(p, [*image, {"role": "assistant", "content": "x"},
                        {"role": "tool", "tool_call_id": "c", "content": "ok"}])
    assert _source(r) == "classified" and up.models[-1] == "mid"  # cheap without vision

    p2 = _tiered(tmp_path / "g", _Up(), plan_flags={"models": ["cheap", "mid", "smart"]})
    await _call(p2, SIMPLE)
    p2.store._conn.execute("UPDATE plans SET flags_json = ?", (json.dumps({"models": ["mid"]}),))
    p2.store._conn.commit()
    r = await _call(p2, SIMPLE)
    assert _source(r) == "classified"
    assert p2.store.get_session_routing("u1", "s1", "auto")["selected_model"] == "mid"


async def test_reasoning_request_drops_model_without_reasoning(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    _set(p.store, "mid", reasoning_levels=["low", "high"])
    await _call(p, SIMPLE)
    assert up.models == ["cheap"]
    r = await _call(p, SIMPLE, reasoning="high")  # cheap does not reason
    assert _source(r) == "classified" and up.models[-1] == "mid"


async def test_no_affinity_without_session_header(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    r1 = await _call(p, SIMPLE, session=None)
    r2 = await _call(p, COMPLEX, session=None)
    r3 = await _call(p, SIMPLE, session=None)  # no memory: back to the cheap model
    assert up.models == ["cheap", "smart", "cheap"]
    assert {_source(r) for r in (r1, r2, r3)} == {"classified"}
    assert p.store._conn.execute("SELECT COUNT(*) FROM session_routing_state").fetchone()[0] == 0


async def test_affinity_isolated_by_user_and_session(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    p.store.create_user("u2", "u2@x.com", "h", "user", "g1", str(tmp_path / "home2"))
    p.supervisor._tokens["tok-2"] = SimpleNamespace(user_id="u2")
    await _call(p, COMPLEX)  # u1/s1 → smart
    assert up.models[-1] == "smart"
    await _call(p, SIMPLE, token="tok-2")  # u2/s1: no inheritance
    assert up.models[-1] == "cheap"
    await _call(p, SIMPLE, session="s2")  # u1/s2: no inheritance
    assert up.models[-1] == "cheap"
    await _call(p, SIMPLE)  # u1/s1 keeps its own
    assert up.models[-1] == "smart"
    n = p.store._conn.execute("SELECT COUNT(*) FROM session_routing_state").fetchone()[0]
    assert n == 3
    assert p.store.get_session_routing("u2", "s1", "auto")["selected_model"] == "cheap"


async def test_requested_key_is_a_separate_row_and_pinned_is_not_stored(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    p.store.set_strategy("balanced", "mid", None)  # fixada
    await _call(p, COMPLEX)  # auto
    await _call(p, SIMPLE, model="strategy:economy")  # policy without a pinned model
    keys = {
        r[0] for r in p.store._conn.execute("SELECT requested_key FROM session_routing_state")
    }
    assert keys == {"auto", "strategy:economy"}
    # the "auto" row (smart) does not leak into the strategy:economy key
    assert p.store.get_session_routing("u1", "s1", "strategy:economy")["selected_model"] == "cheap"
    # pinned and explicit name: stable by construction, nothing is written
    r = await _call(p, SIMPLE, model="strategy:balanced")
    assert _source(r) == "pinned" and up.models[-1] == "mid"
    r = await _call(p, SIMPLE, model="smart")
    assert _source(r) == "explicit" and up.models[-1] == "smart"
    n = p.store._conn.execute("SELECT COUNT(*) FROM session_routing_state").fetchone()[0]
    assert n == 2


async def test_explicit_strategy_is_reranked_on_each_message_but_stable_in_tool_loop(
    tmp_path: Path,
) -> None:
    """`strategy:performance` without a pinned model is the user's choice, not a heuristic:
    a model stored earlier (here a cheap one, tier "advanced") must not stick through the
    tier ratchet on later messages. Inside a tool loop the stored pick is still reused."""
    up = _Up()
    p = _tiered(tmp_path, up)
    p.store.upsert_session_routing(
        "u1", "s1", "strategy:performance", selected_model="cheap", tier="advanced"
    )
    r = await _call(p, SIMPLE, model="strategy:performance")  # fresh user message
    assert up.models[-1] == "smart" and _source(r) == "classified"
    row = p.store.get_session_routing("u1", "s1", "strategy:performance")
    assert row["selected_model"] == "smart"
    # same turn's tool loop keeps the pick (provider prompt cache) ...
    r = await _call(p, TOOL_LOOP, model="strategy:performance")
    assert up.models[-1] == "smart" and _source(r) == "affinity"
    # ... and the next user message is ranked again (no ratchet by heuristic tier)
    p.store.upsert_session_routing(
        "u1", "s1", "strategy:performance", selected_model="mid", tier="advanced"
    )
    r = await _call(p, SIMPLE, model="strategy:performance")
    assert up.models[-1] == "smart" and _source(r) == "classified"


async def test_clear_session_routing_resets_affinity(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    await _call(p, COMPLEX)
    assert _source(await _call(p, SIMPLE)) == "affinity"
    assert p.store.clear_session_routing("u1", "s1") == 1
    r = await _call(p, SIMPLE)
    assert _source(r) == "classified" and up.models[-1] == "cheap"


async def test_local_strategy_affinity_never_reuses_cloud_model(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    box = _add_provider(p.store, "box", local=True)
    _set(p.store, "cheap", provider_id=box["id"])
    await _call(p, SIMPLE, model="strategy:local")
    assert up.models == ["cheap"]
    # forcibly planted: cloud model stored under the local strategy key
    p.store.upsert_session_routing(
        "u1", "s1", "strategy:local", selected_model="smart", tier="advanced"
    )
    await _call(p, SIMPLE, model="strategy:local")
    assert up.models[-1] == "cheap"


# ── 3.2 ladder in the proxy ──────────────────────────────────────────────────


def _ladder(tmp_path: Path, up: _Up, **kw: Any) -> SimpleNamespace:
    """primary (default, router) · backup (router fallback) · strong
    (best quality, reasons). Only primary/backup enter the direct choice."""
    p = _llm_platform(
        tmp_path,
        models=[
            {"name": "primary", "default": True, "input_price": 1.0, "output_price": 1.0},
            {"name": "backup", "input_price": 2.0, "output_price": 2.0},
            {"name": "strong", "input_price": 30.0, "output_price": 30.0},
        ],
        upstream=up,
        router=RouterPayload(default_model="primary", fallback_model="backup"),
        **kw,
    )
    _set(p.store, "primary", quality={"general": 0.3})
    _set(p.store, "backup", quality={"general": 0.4})
    _set(p.store, "strong", quality={"general": 0.99}, reasoning_levels=["low", "medium", "high"])
    return p


async def test_primary_fails_once_retry_same_model_succeeds(tmp_path: Path) -> None:
    up = _Up(flaky={"primary": 1})
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 200 and up.models == ["primary", "primary"]
    assert r.headers[ATTEMPTS_HEADER] == "2"
    assert p.quota.reconciled[0]["model"] == "primary" and p.quota.released == []


async def test_transport_failure_retries_same_model(tmp_path: Path) -> None:
    up = _Up(flaky={"primary": 1}, status=0)  # status 0 = transport error
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 200 and up.models == ["primary", "primary"]


async def test_429_retries_same_model(tmp_path: Path) -> None:
    up = _Up(flaky={"primary": 1}, status=429)
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 200 and up.models == ["primary", "primary"]


async def test_primary_dead_falls_back(tmp_path: Path) -> None:
    up = _Up(dead=("primary",))
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 200 and up.models == ["primary", "primary", "backup"]
    assert r.headers[ATTEMPTS_HEADER] == "3"
    rec = p.quota.reconciled[0]
    assert rec["model"] == "backup"  # usage grava quem atendeu


async def test_both_dead_escalates_with_higher_reasoning(tmp_path: Path) -> None:
    up = _Up(dead=("primary", "backup"))
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None, reasoning="low")
    assert r.status_code == 200
    assert up.models == ["primary", "primary", "backup", "strong"]
    assert r.headers[ATTEMPTS_HEADER] == "4"
    # only the escalation raises the level: low → medium (primary/backup do not reason)
    assert [b.get("reasoning_effort") for b in up.bodies] == [None, None, None, "medium"]
    assert r.headers["x-nexus-reasoning-effective"] == "medium"
    assert p.quota.reconciled[0]["model"] == "strong"


async def test_escalation_streaming(tmp_path: Path) -> None:
    up = _Up(dead=("primary", "backup"))
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None, reasoning="low", stream=True)
    assert r.status_code == 200 and up.models[-1] == "strong"
    assert r.headers[ATTEMPTS_HEADER] == "4" and _source(r) == "classified"
    assert up.bodies[-1]["reasoning_effort"] == "medium" and up.bodies[-1]["stream"] is True
    assert p.quota.reconciled[0]["model"] == "strong"


async def test_everything_dead_returns_last_error_with_attempts(tmp_path: Path) -> None:
    up = _Up(dead=("primary", "backup", "strong"))
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 500 and len(up.bodies) == 4
    assert r.headers[ATTEMPTS_HEADER] == "4"
    assert len(p.quota.released) == 1 and p.quota.reconciled == []


@pytest.mark.parametrize("limit", [1, 2, 3, 4])
async def test_max_total_attempts_respected(tmp_path: Path, limit: int) -> None:
    up = _Up(dead=("primary", "backup", "strong"))
    p = _ladder(tmp_path, up)
    p.config.max_total_attempts = limit
    r = await _call(p, SIMPLE, session=None)
    assert len(up.bodies) == limit and r.headers[ATTEMPTS_HEADER] == str(limit)


async def test_transport_error_everywhere_is_502_with_attempts(tmp_path: Path) -> None:
    up = _Up(dead=("primary", "backup", "strong"), status=0)
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 502 and r.headers[ATTEMPTS_HEADER] == "4"


async def test_4xx_does_not_retry(tmp_path: Path) -> None:
    up = _Up(dead=("primary",), status=400)
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 400 and up.models == ["primary"]
    assert r.headers[ATTEMPTS_HEADER] == "1"
    assert len(p.quota.released) == 1


async def test_4xx_does_not_touch_fail_count(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    await _call(p, SIMPLE)
    up.dead.add("cheap")
    up.status = 400
    r = await _call(p, SIMPLE)
    assert r.status_code == 400
    assert p.store.get_session_routing("u1", "s1", "auto")["fail_count"] == 0


async def test_explicit_model_retries_but_never_escalates(tmp_path: Path) -> None:
    up = _Up(dead=("primary", "backup"))
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, model="primary", session=None)
    # retry on the same model + configured fallback; "strong" never (the pin holds)
    assert r.status_code == 500 and up.models == ["primary", "primary", "backup"]
    assert _source(r) == "explicit" and r.headers[ATTEMPTS_HEADER] == "3"


async def test_auto_without_router_config_escalates_via_performance_ranking(
    tmp_path: Path,
) -> None:
    up = _Up(dead=("cheap", "mid"))
    p = _tiered(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    # economy: cheap, retry, fallback mid, escalation → smart (melhor `performance`)
    assert up.models == ["cheap", "cheap", "mid", "smart"] and r.status_code == 200


async def test_local_strategy_ladder_is_fail_closed(tmp_path: Path) -> None:
    up = _Up(dead=("l1", "l2"))
    p = _llm_platform(
        tmp_path,
        models=[
            {"name": "l1", "input_price": 0.0, "output_price": 0.0},
            {"name": "l2", "input_price": 0.0, "output_price": 0.0},
            {"name": "cloud", "input_price": 30.0, "output_price": 30.0, "default": True},
        ],
        upstream=up,
    )
    box = _add_provider(p.store, "box", local=True)
    _set(p.store, "l1", provider_id=box["id"])
    _set(p.store, "l2", provider_id=box["id"])
    _set(p.store, "cloud", quality={"general": 1.0})
    r = await _call(p, SIMPLE, model="strategy:local", session=None)
    # primary, retry, local fallback — escalation would only have locals (already tried)
    assert r.status_code == 500 and "cloud" not in up.models
    assert up.models == ["l1", "l1", "l2"]

    # a single local model: only the retry; never cloud
    up2 = _Up(dead=("l1",))
    p2 = _llm_platform(
        tmp_path / "b",
        models=[
            {"name": "l1"},
            {"name": "cloud", "default": True},
        ],
        upstream=up2,
    )
    box2 = _add_provider(p2.store, "box", local=True)
    _set(p2.store, "l1", provider_id=box2["id"])
    r = await _call(p2, SIMPLE, model="strategy:local", session=None)
    assert r.status_code == 500 and up2.models == ["l1", "l1"]


async def test_streaming_headers_and_no_retry_after_first_chunk(tmp_path: Path) -> None:
    up = _Up(flaky={"cheap": 1})
    p = _tiered(tmp_path, up)
    r = await _call(p, SIMPLE, stream=True)
    assert r.status_code == 200 and up.models == ["cheap", "cheap"]
    assert r.headers[ATTEMPTS_HEADER] == "2" and _source(r) == "classified"
    r = await _call(p, SIMPLE, stream=True)
    assert _source(r) == "affinity" and r.headers[ATTEMPTS_HEADER] == "1"


async def test_usage_keeps_real_upstream_of_the_serving_attempt(tmp_path: Path) -> None:
    from nexus_platform_server.db import USAGE_UPSTREAM

    up = _Up(dead=("primary",))
    p = _ladder(tmp_path, up)
    _set(p.store, "backup", upstream_model="backup-upstream-v2")
    seen: list[tuple[str, str]] = []
    fake = p.quota

    class _Quota:
        check_and_reserve = fake.check_and_reserve
        release = fake.release

        def reconcile(self, user_id: str, est: float, actual: float, **kw: Any) -> None:
            seen.append(USAGE_UPSTREAM.get())
            fake.reconcile(user_id, est, actual, **kw)

    p.quota = _Quota()
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 200
    assert seen[0][0] == "backup-upstream-v2"
    assert up.models[-1] == "backup-upstream-v2"


# ── clearing the context zeroes the routing affinity ───────────────────────────
@pytest.mark.parametrize(
    "method,path,status,cleared",
    [
        ("POST", "sessions/s1/clear-context", 200, True),
        ("POST", "sessions/s1/clear-context/", 204, True),
        ("DELETE", "sessions/s1", 200, True),
        ("POST", "sessions/s1/clear-context", 500, False),  # falhou: nada some
        ("GET", "sessions/s1", 200, False),
        ("POST", "sessions/s1/rollback", 200, False),  # rewinding keeps the model
        ("DELETE", "sessions/s1/messages/3", 200, False),
    ],
)
def test_clear_context_resets_affinity(method: str, path: str, status: int, cleared: bool) -> None:
    from types import SimpleNamespace

    from nexus_platform_server.proxy import _reset_affinity_if_needed

    calls: list[tuple[str, str]] = []
    store = SimpleNamespace(clear_session_routing=lambda uid, sid: calls.append((uid, sid)))
    _reset_affinity_if_needed(SimpleNamespace(store=store), "u1", method, path, status)
    assert calls == ([("u1", "s1")] if cleared else [])


# ── turn classification goes in the headers (friendly UI, without exposing the model) ───


async def test_response_carries_tier_and_domain_headers(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    r1 = await _call(p, SIMPLE)
    assert r1.headers[TIER_HEADER] == "simple" and r1.headers[DOMAIN_HEADER]
    # with affinity the header reflects the stored tier, not the loop content's
    r2 = await _call(p, TOOL_LOOP)
    assert r2.headers[TIER_HEADER] == "simple"
    # streaming: the headers go out before the 1st token
    r3 = await _call(p, COMPLEX, stream=True, session="s-stream")
    assert r3.headers[TIER_HEADER] in {"complex", "advanced"}


async def test_affinity_keeps_model_and_tier_but_reports_the_current_domain(tmp_path: Path) -> None:
    """The hint/audit describe the current message: after "oi" (general), a short
    code request reuses the model, but the domain seen is `coding` — not the 1st utterance's."""
    up = _Up()
    p = _tiered(tmp_path, up)
    r1 = await _call(p, SIMPLE)
    assert r1.headers[DOMAIN_HEADER] == "general" and _source(r1) == "classified"
    r2 = await _call(p, [{"role": "user", "content": "Escreva um script Python simples"}])
    assert _source(r2) == "affinity" and up.models[-1] == "cheap"  # modelo/tier mantidos
    assert r2.headers[DOMAIN_HEADER] == "coding"
    assert p.store.get_session_routing("u1", "s1", "auto")["domain"] == "coding"
