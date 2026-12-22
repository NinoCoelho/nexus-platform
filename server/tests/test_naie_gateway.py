# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""NAIE phase 1 (gateway): new model columns, admin API, routing
flags and reasoning resolver (unit + integration with the proxy).

Hermetic: same pattern as test_models_ctx_vision (real store in tmp_path,
MockTransport upstream that records the received body)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from nexus_platform_server import routes_models
from nexus_platform_server.config import ModelEntry
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.llm_proxy import _default_reasoning, chat_completions
from nexus_platform_server.reasoning import parse_reasoning, resolve_reasoning
from nexus_platform_server.routes_models import ModelPatch, ModelPayload
from test_models_router import (
    _UPSTREAM_OK,
    RouterPayload,
    _config,
    _llm_platform,
    _LLMRequest,
    _request,
)
from test_models_v21 import _provider_with_key


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")


def _entry(levels: tuple[str, ...] = ("low", "medium", "high", "max")) -> ModelEntry:
    return ModelEntry(name="m", base_url="http://x", api_key_env="", upstream_model="m",
                      reasoning_levels=levels)


# ── migration ────────────────────────────────────────────────────────────────


def test_migration_adds_naie_columns_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "platform.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE models(name TEXT PRIMARY KEY, base_url TEXT, api_key_env TEXT,"
                 " upstream_model TEXT, input_price REAL, output_price REAL, is_default INTEGER,"
                 " enabled INTEGER, updated_at TEXT, provider_id TEXT)")
    conn.execute("INSERT INTO models(name, enabled) VALUES('old', 1)")
    conn.commit()
    conn.close()
    store = PlatformStore(db)
    row = store.list_models()[0]
    assert row["reasoning_levels"] == [] and row["quality"] == {}
    assert row["deployment"] == "" and row["routing_enabled"] == 1
    assert row["allow_fallback"] == 1 and row["cached_input_price"] is None
    PlatformStore(db)  # idempotente


# ── API admin ───────────────────────────────────────────────────────────────


def _admin(tmp_path: Path, local: bool = False):
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    pid = _provider_with_key(store)
    if local:
        store._conn.execute("UPDATE providers SET local = 1 WHERE id = ?", (pid,))
        store._conn.commit()
    return store, request, pid


def test_defaults_and_real_types(tmp_path: Path) -> None:
    _, request, pid = _admin(tmp_path)
    m = routes_models.create_model(ModelPayload(name="m", provider_id=pid, upstream_model="u"), request)
    assert m["reasoning_levels"] == [] and m["quality"] == {} and m["deployment"] == ""
    assert m["routing_enabled"] is True and m["allow_fallback"] is True
    assert m["cached_input_price"] is None and m["deployment_effective"] == "cloud"


def test_create_patch_round_trip_every_field(tmp_path: Path) -> None:
    _, request, pid = _admin(tmp_path)
    m = routes_models.create_model(ModelPayload(
        name="m", provider_id=pid, upstream_model="u", context_window=64000, vision=True,
        reasoning_levels=["max", "low", "low"], quality={"coding": 0.9, "writing": 0.5},
        deployment="private", routing_enabled=False, allow_fallback=False,
        cached_input_price=0.25), request)
    assert m["reasoning_levels"] == ["low", "max"]  # dedupe + canonical order
    assert m["quality"] == {"coding": 0.9, "writing": 0.5}
    assert m["deployment"] == "private" and m["deployment_effective"] == "private"
    assert m["routing_enabled"] is False and m["allow_fallback"] is False
    assert m["cached_input_price"] == 0.25
    # unrelated PATCH preserves ALL fields
    p = routes_models.patch_model("m", ModelPatch(input_price=3.0), request)
    for key in ("reasoning_levels", "quality", "deployment", "routing_enabled",
                "allow_fallback", "cached_input_price", "context_window", "vision"):
        assert p[key] == m[key], key
    # PATCH of each field in isolation
    p = routes_models.patch_model("m", ModelPatch(reasoning_levels=["medium"]), request)
    assert p["reasoning_levels"] == ["medium"] and p["quality"] == m["quality"]
    p = routes_models.patch_model("m", ModelPatch(quality={"general": 1}), request)
    assert p["quality"] == {"general": 1.0}
    p = routes_models.patch_model("m", ModelPatch(deployment="cloud"), request)
    assert p["deployment"] == "cloud"
    p = routes_models.patch_model("m", ModelPatch(routing_enabled=True, allow_fallback=True), request)
    assert p["routing_enabled"] is True and p["allow_fallback"] is True
    p = routes_models.patch_model("m", ModelPatch(cached_input_price=0.0), request)
    assert p["cached_input_price"] == 0.0  # legitimate zero != unknown
    # explicit null clears; absent preserves
    p = routes_models.patch_model("m", ModelPatch(cached_input_price=None), request)
    assert p["cached_input_price"] is None
    p = routes_models.patch_model("m", ModelPatch(deployment=""), request)
    assert p["deployment"] == "" and p["reasoning_levels"] == ["medium"]
    # clear list/quality with explicit empties
    p = routes_models.patch_model("m", ModelPatch(reasoning_levels=[], quality={}), request)
    assert p["reasoning_levels"] == [] and p["quality"] == {}
    listed = routes_models.list_models(request)[0]
    assert listed["routing_enabled"] is True and listed["deployment_effective"] == "cloud"


def test_patch_preserves_cached_price_when_absent(tmp_path: Path) -> None:
    _, request, pid = _admin(tmp_path)
    routes_models.create_model(ModelPayload(
        name="m", provider_id=pid, upstream_model="u", cached_input_price=1.5), request)
    p = routes_models.patch_model("m", ModelPatch(vision=True), request)
    assert p["cached_input_price"] == 1.5


@pytest.mark.parametrize("kwargs", [
    {"reasoning_levels": ["ultra"]},
    {"quality": {"coding": 1.5}},
    {"quality": {"coding": -0.1}},
    {"quality": {"math": 0.5}},
    {"deployment": "mars"},
    {"cached_input_price": -1},
])
def test_validation_errors(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ModelPayload(name="m", provider_id="p", upstream_model="u", **kwargs)
    with pytest.raises(ValidationError):
        ModelPatch(**kwargs)


def test_deployment_effective_derivation(tmp_path: Path) -> None:
    store, request, pid = _admin(tmp_path, local=True)
    m = routes_models.create_model(ModelPayload(name="m", provider_id=pid, upstream_model="u"), request)
    assert m["deployment_effective"] == "local"
    m = routes_models.patch_model("m", ModelPatch(deployment="private"), request)
    assert m["deployment_effective"] == "private"
    m = routes_models.patch_model("m", ModelPatch(deployment="cloud"), request)
    assert m["deployment_effective"] == "cloud"
    # private counts as NOT local for the local strategy
    with pytest.raises(HTTPException) as exc:
        routes_models.put_strategy("local", routes_models.StrategyPayload(model="m"), request)
    assert exc.value.status_code == 409


def test_toml_seed_carries_new_fields(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    entry = ModelEntry(name="t", base_url="http://x/v1", api_key_env="K", upstream_model="t",
                       default=True, reasoning_levels=("low", "high"), quality={"coding": 0.7},
                       deployment="private", routing_enabled=False, allow_fallback=False,
                       cached_input_price_per_mtok=0.1)
    cfg = SimpleNamespace(models={"t": entry}, default_model="t")
    assert routes_models.seed_models_from_config(cfg, store) == 1
    row = store.list_models()[0]
    assert row["reasoning_levels"] == ["low", "high"] and row["quality"] == {"coding": 0.7}
    assert row["deployment"] == "private" and row["routing_enabled"] == 0
    assert row["allow_fallback"] == 0 and row["cached_input_price"] == 0.1


# ── resolvedor (unit) ───────────────────────────────────────────────────────


def test_parse_reasoning() -> None:
    assert parse_reasoning("HIGH") == "high" and parse_reasoning(" Auto ") == "auto"
    assert parse_reasoning("off") == "off"
    for bad in (None, "", "ultra", 3, {}):
        assert parse_reasoning(bad) is None


def test_economy_defaults_auto_reasoning_to_medium() -> None:
    # economy pins medium when the client leaves reasoning on auto/absent...
    assert _default_reasoning("economy", None) == "medium"
    assert _default_reasoning("economy", "auto") == "medium"
    # ...but an explicit client level (even off) always wins,
    for lvl in ("off", "low", "high", "max"):
        assert _default_reasoning("economy", lvl) == lvl
    # and other strategies keep the model default.
    for strat in ("balanced", "performance", "local", "auto", None):
        assert _default_reasoning(strat, None) is None
        assert _default_reasoning(strat, "auto") == "auto"
    # a model without declared levels still never receives the parameter
    r = resolve_reasoning(_default_reasoning("economy", None), _entry(()), local=False)
    assert r.effective == "unsupported" and r.payload_patch == {}
    r = resolve_reasoning(_default_reasoning("economy", None), _entry(("low", "medium", "high")), local=False)
    assert r.effective == "medium" and r.payload_patch == {"reasoning_effort": "medium"}


def test_unsupported_never_sends() -> None:
    for req in (None, "auto", "off", "high"):
        r = resolve_reasoning(req, _entry(()), local=False)
        assert r.effective == "unsupported" and r.payload_patch == {}
    assert resolve_reasoning("off", _entry(()), local=True).payload_patch == {}


def test_auto_and_none_let_model_default() -> None:
    for req in (None, "auto"):
        r = resolve_reasoning(req, _entry(), local=False)
        assert r.effective == "auto" and r.payload_patch == {}


def test_off_cloud_vs_local() -> None:
    assert resolve_reasoning("off", _entry(), local=False).payload_patch == {}
    r = resolve_reasoning("off", _entry(), local=True)
    assert r.effective == "off"
    assert r.payload_patch == {"chat_template_kwargs": {"enable_thinking": False}}


def test_levels_and_clamping() -> None:
    e = _entry(("low", "medium", "high"))
    r = resolve_reasoning("max", e, local=False)
    assert r.effective == "high" and r.payload_patch == {"reasoning_effort": "high"}
    r = resolve_reasoning("medium", e, local=False)
    assert r.effective == "medium" and r.payload_patch == {"reasoning_effort": "medium"}
    # declared max: goes as 'high' on the wire, effective stays max
    r = resolve_reasoning("max", _entry(), local=False)
    assert r.effective == "max" and r.payload_patch == {"reasoning_effort": "high"}
    # below everything available: the lowest declared
    r = resolve_reasoning("low", _entry(("high", "max")), local=False)
    assert r.effective == "high" and r.payload_patch == {"reasoning_effort": "high"}
    # hole: medium requested, only low/high → tie favors the lowest
    assert resolve_reasoning("medium", _entry(("low", "high")), local=False).effective == "low"


def test_local_uses_enable_thinking() -> None:
    r = resolve_reasoning("high", _entry(), local=True)
    assert r.effective == "high"
    assert r.payload_patch == {"chat_template_kwargs": {"enable_thinking": True}}


def test_client_explicit_wins() -> None:
    r = resolve_reasoning("high", _entry(), local=False, body={"reasoning_effort": "low"})
    assert r.payload_patch == {} and r.reason == "client_explicit"
    r = resolve_reasoning("off", _entry(), local=True,
                          body={"chat_template_kwargs": {"enable_thinking": True}})
    assert r.payload_patch == {} and r.reason == "client_explicit"


# ── proxy: integration ───────────────────────────────────────────────


class _Recorder:
    """Upstream that records the raw body; per-call status script."""

    def __init__(self, statuses: list[int] | None = None) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.statuses = statuses or [200]

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        status = self.statuses[min(len(self.bodies) - 1, len(self.statuses) - 1)]
        body = json.loads(request.content)
        if body.get("stream") and status == 200:
            async def gen():
                yield b'data: {"choices":[{"delta":{"content":"x"}}],"usage":{"prompt_tokens":1,"completion_tokens":1}}\n\n'
                yield b"data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=gen())
        return httpx.Response(status, json=_UPSTREAM_OK if status == 200 else {"e": 1})


def _plat(tmp_path: Path, rec: _Recorder, models: list[dict[str, Any]], router=None):
    p = _llm_platform(tmp_path, models=models, upstream=rec, router=router)  # type: ignore[arg-type]
    for m in models:
        sets = {k: v for k, v in m.items() if k in (
            "reasoning_levels", "routing_enabled", "allow_fallback", "deployment")}
        if "reasoning_levels" in sets:
            sets["reasoning_levels"] = json.dumps(sets["reasoning_levels"])
        for k, v in sets.items():
            p.store._conn.execute(f"UPDATE models SET {k} = ? WHERE name = ?",
                                  (int(v) if isinstance(v, bool) else v, m["name"]))
    p.store._conn.commit()
    return p


async def _call(p, body: dict[str, Any], header: str | None = None):
    req = _LLMRequest(p, body)
    if header is not None:
        req.headers["x-nexus-reasoning"] = header
    return await chat_completions(req)


_BODY = {"model": "rm", "messages": [{"role": "user", "content": "oi"}]}


async def test_header_reaches_reasoning_model_only(tmp_path: Path) -> None:
    rec = _Recorder()
    p = _plat(tmp_path, rec, [
        {"name": "rm", "default": True, "reasoning_levels": ["low", "medium", "high"]},
        {"name": "plain"}])
    resp = await _call(p, dict(_BODY), "max")
    assert resp.status_code == 200
    assert rec.bodies[-1]["reasoning_effort"] == "high"
    assert resp.headers["x-nexus-reasoning-effective"] == "high"
    resp = await _call(p, {**_BODY, "model": "plain"}, "high")
    assert "reasoning_effort" not in rec.bodies[-1]
    assert "chat_template_kwargs" not in rec.bodies[-1]
    assert resp.headers["x-nexus-reasoning-effective"] == "unsupported"
    # no request: nothing is sent
    await _call(p, dict(_BODY))
    assert "reasoning_effort" not in rec.bodies[-1]


async def test_inference_never_leaks_and_body_alternative(tmp_path: Path) -> None:
    rec = _Recorder()
    p = _plat(tmp_path, rec, [{"name": "rm", "default": True, "reasoning_levels": ["low", "high"]},
                              {"name": "plain"}])
    body = {**_BODY, "inference": {"reasoning": "low"}}
    resp = await _call(p, body)
    assert "inference" not in rec.bodies[-1] and rec.bodies[-1]["reasoning_effort"] == "low"
    assert "inference" in body  # the caller's body is not mutated
    # header vence o corpo
    await _call(p, {**_BODY, "inference": {"reasoning": "low"}}, "high")
    assert rec.bodies[-1]["reasoning_effort"] == "high"
    # model without support: inference disappears all the same
    await _call(p, {**_BODY, "model": "plain", "inference": {"reasoning": "high"}})
    assert "inference" not in rec.bodies[-1] and "reasoning_effort" not in rec.bodies[-1]
    # garbage in inference is discarded without error
    resp = await _call(p, {**_BODY, "inference": "lixo"}, "bogus")
    assert resp.status_code == 200 and "inference" not in rec.bodies[-1]


async def test_client_explicit_effort_kept(tmp_path: Path) -> None:
    rec = _Recorder()
    p = _plat(tmp_path, rec, [{"name": "rm", "default": True, "reasoning_levels": ["low", "high"]}])
    await _call(p, {**_BODY, "reasoning_effort": "low"}, "high")
    assert rec.bodies[-1]["reasoning_effort"] == "low"


async def test_local_provider_uses_enable_thinking(tmp_path: Path) -> None:
    rec = _Recorder()
    p = _plat(tmp_path, rec, [{"name": "rm", "default": True, "reasoning_levels": ["low", "high"],
                               "deployment": "local"}])
    # a row without a provider is never local: mark a truly local provider
    pid = _provider_with_key(p.store)
    p.store._conn.execute("UPDATE providers SET local = 1 WHERE id = ?", (pid,))
    p.store._conn.execute("UPDATE models SET provider_id = ?", (pid,))
    p.store._conn.commit()
    await _call(p, dict(_BODY), "off")
    assert rec.bodies[-1]["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in rec.bodies[-1]


async def test_streaming_header_and_payload(tmp_path: Path) -> None:
    rec = _Recorder()
    p = _plat(tmp_path, rec, [{"name": "rm", "default": True, "reasoning_levels": ["medium"]}])
    resp = await _call(p, {**_BODY, "stream": True}, "high")
    async for _ in resp.body_iterator:
        pass
    assert rec.bodies[-1]["reasoning_effort"] == "medium"
    assert resp.headers["x-nexus-reasoning-effective"] == "medium"


@pytest.mark.parametrize("stream", [False, True])
async def test_fallback_attempt_has_own_resolution(tmp_path: Path, stream: bool) -> None:
    rec = _Recorder(statuses=[500, 500, 200])  # primary, retry on the same model, fallback
    p = _plat(tmp_path, rec, [
        {"name": "rm", "default": True, "reasoning_levels": ["low", "high"]},
        {"name": "fb"}],
        router=RouterPayload(default_model="rm", fallback_model="fb"))
    resp = await _call(p, {**_BODY, "stream": stream}, "high")
    if stream:
        async for _ in resp.body_iterator:
            pass
    assert rec.bodies[0]["reasoning_effort"] == "high"
    assert rec.bodies[1]["reasoning_effort"] == "high"  # retry on the same model
    assert "reasoning_effort" not in rec.bodies[2]  # fb does not declare support
    assert resp.headers["x-nexus-reasoning-effective"] == "unsupported"


# ── routing flags ─────────────────────────────────────────────────────


async def test_routing_disabled_excluded_from_auto_but_explicit_works(tmp_path: Path) -> None:
    rec = _Recorder()
    p = _plat(tmp_path, rec, [
        {"name": "hidden", "default": True, "routing_enabled": False},
        {"name": "open"}])
    await _call(p, {**_BODY, "model": "auto"})
    assert rec.bodies[-1]["model"] == "open"
    await _call(p, {**_BODY, "model": "strategy:automatic"})
    assert rec.bodies[-1]["model"] == "open"
    await _call(p, {**_BODY, "model": "hidden"})  # explicit name still applies
    assert rec.bodies[-1]["model"] == "hidden"


async def test_routing_disabled_everywhere_is_503(tmp_path: Path) -> None:
    rec = _Recorder()
    p = _plat(tmp_path, rec, [{"name": "only", "default": True, "routing_enabled": False}])
    resp = await _call(p, {**_BODY, "model": "auto"})
    assert resp.status_code == 503 and rec.bodies == []


async def test_allow_fallback_false_is_never_fallback(tmp_path: Path) -> None:
    rec = _Recorder(statuses=[500])
    p = _plat(tmp_path, rec, [
        {"name": "a", "default": True}, {"name": "b", "allow_fallback": False}],
        router=RouterPayload(default_model="a", fallback_model="b"))
    resp = await _call(p, {**_BODY, "model": "a"})
    assert resp.status_code == 500 and len(rec.bodies) == 2  # only the retry on the same model
    assert {b["model"] for b in rec.bodies} == {"a"}
    # but it is still selectable by name
    rec.statuses = [200]
    resp = await _call(p, {**_BODY, "model": "b"})
    assert resp.status_code == 200
