# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Phase 5 — models v2: providers, strategies and per-strategy tracking.

Coverage: idempotent migrations (including a legacy database without the
new columns); CRUD of /admin/providers (409 provider_in_use, api_key_env only a
env var NAME); models with provider_id (resolution inherits base_url/key
from the provider; disabled provider ⇒ unresolvable/404); /admin/strategies
(validations — local requires a local provider in BOTH); resolution by
strategy in the proxy (economy uses the row without heuristics, fallback of the
row; labels automatic/''/strategy in usage; local NEVER falls into cloud —
503 strategy_unconfigured); group gate per strategy; usage aggregate
per model × strategy.

Hermetic: same pattern as test_models_router.py — real store in tmp_path,
simulated upstream with httpx.MockTransport, zero subprocesses.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from nexus_platform_server import routes_models, routes_providers
from nexus_platform_server.db import USAGE_STRATEGY, PlatformStore
from nexus_platform_server.llm_proxy import resolve_model
from nexus_platform_server.routes_models import (
    ModelPayload,
    RouterPayload,
    StrategyPayload,
)
from nexus_platform_server.routes_providers import ProviderPatch, ProviderPayload
from test_models_router import (
    _UPSTREAM_OK,
    _ScriptedUpstream,
    _chat,
    _config,
    _llm_platform,
    _request,
)

# ── hermetic ───────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # The proxy injects Authorization from the env name — the fake upstream charges for the right key.
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")


def _add_provider(store: PlatformStore, name: str, *, local: bool) -> dict[str, Any]:
    pid = uuid.uuid4().hex
    store.create_provider(
        provider_id=pid,
        name=name,
        base_url=f"http://{name}/v1",
        api_key_env="PLATFORM_TEST_UPSTREAM_KEY",
        local=local,
        enabled=True,
    )
    provider = store.get_provider(pid)
    assert provider is not None
    return provider


def _amend_model(
    platform: SimpleNamespace,
    name: str,
    provider_id: str | None,
    *,
    base_url: str = "http://127.0.0.1:1/v1",
    default: bool = False,
    enabled: bool = True,
) -> None:
    """Re-upsert binding provider_id on a model already seeded by _llm_platform."""
    platform.store.upsert_model(
        name=name,
        base_url=base_url,
        api_key_env="PLATFORM_TEST_UPSTREAM_KEY",
        upstream_model=name,
        input_price=30.0,
        output_price=30.0,
        is_default=default,
        enabled=enabled,
        provider_id=provider_id,
    )


# ── idempotent migrations ───────────────────────────────────────────────────


def _columns(db_path: Path, table: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        return {
            str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
    finally:
        conn.close()


def test_store_migration_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "platform.db"
    PlatformStore(db)
    PlatformStore(db)  # second pass — no-op, no error
    assert "provider_id" in _columns(db, "models")
    assert "strategy" in _columns(db, "usage_events")
    assert {"upstream_model", "provider_id"} <= _columns(db, "usage_events")
    store = PlatformStore(db)
    assert store.list_providers() == []  # strategies/providers start empty
    assert store.get_strategy("economy") is None


def test_migration_from_legacy_schema(tmp_path: Path) -> None:
    """A database created with the PREVIOUS schema (without provider_id/strategy) migrates and
    the legacy rows keep working (provider_id NULL, strategy '')."""
    db = tmp_path / "platform.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE models(name TEXT PRIMARY KEY, base_url TEXT, api_key_env TEXT,"
        " upstream_model TEXT, input_price REAL, output_price REAL, is_default INTEGER,"
        " enabled INTEGER, updated_at TEXT)"
    )
    conn.execute(
        "CREATE TABLE usage_events(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT"
        " NOT NULL, ts TEXT NOT NULL, kind TEXT NOT NULL, model TEXT,"
        " input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,"
        " cost_usd REAL DEFAULT 0, session_id TEXT, call_ref TEXT)"
    )
    conn.execute(
        "INSERT INTO models VALUES('legado','http://x/v1','K','legado',1,1,1,1,'t')"
    )
    conn.execute(
        "INSERT INTO usage_events(user_id, ts, kind, model, input_tokens,"
        " output_tokens, cost_usd) VALUES('u1','t','llm','legado',1,2,0.5)"
    )
    conn.commit()
    conn.close()

    store = PlatformStore(db)
    PlatformStore(db)  # idempotent over the already-migrated database
    row = store.list_models()[0]
    assert row["provider_id"] is None  # legacy row stays without a provider
    assert store.usage_by_model_strategy()["rows"] == [
        {
            "model": "legado",
            "strategy": "",
            "calls": 1,
            "input_tokens": 1,
            "output_tokens": 2,
            "cached_input_tokens": 0,
            "cost_usd": pytest.approx(0.5),
        }
    ]
    store.insert_usage("u1", "llm", "legado", 3, 4, 0.1, strategy="automatic")
    strategies = {r["strategy"]: r["calls"] for r in store.usage_by_model_strategy()["rows"]}
    assert strategies == {"": 1, "automatic": 1}


# ── CRUD /admin/providers ────────────────────────────────────────────────────


def test_provider_crud_and_validations(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))

    created = routes_providers.create_provider(
        ProviderPayload(
            name="ollama",
            base_url="http://127.0.0.1:11434/v1",
            api_key_env="OLLAMA_KEY",
            local=True,
        ),
        request,
    )
    assert len(created["id"]) == 32  # uuid hex gerado no create
    assert created["local"] == 1 and created["enabled"] == 1

    with pytest.raises(HTTPException) as exc:  # duplicate name
        routes_providers.create_provider(ProviderPayload(name="ollama"), request)
    assert exc.value.status_code == 409

    with pytest.raises(ValidationError):  # a key value is NEVER accepted
        ProviderPayload(name="x", api_key_env="sk-live-secret")
    with pytest.raises(ValidationError):  # env name must be UPPERCASE
        ProviderPayload(name="x", api_key_env="lowercase")
    with pytest.raises(ValidationError):
        ProviderPayload(name="x", base_url="ftp://host")

    patched = routes_providers.patch_provider(
        created["id"], ProviderPatch(local=False, api_key_env="OTHER_KEY"), request
    )
    assert patched["local"] == 0
    assert patched["api_key_env"] == "OTHER_KEY"
    assert patched["base_url"] == "http://127.0.0.1:11434/v1"  # campo ausente fica

    with pytest.raises(HTTPException) as exc:
        routes_providers.patch_provider("nope", ProviderPatch(local=True), request)
    assert exc.value.status_code == 404

    p2 = routes_providers.create_provider(ProviderPayload(name="p2"), request)
    with pytest.raises(HTTPException) as exc:  # rename to a name in use
        routes_providers.patch_provider(
            p2["id"], ProviderPatch(name="ollama"), request
        )
    assert exc.value.status_code == 409

    # DELETE with a model referencing → 409 provider_in_use (no cascade)
    store.upsert_model(
        name="m", base_url="http://x/v1", api_key_env="K", upstream_model="m",
        input_price=1, output_price=1, is_default=False, enabled=True,
        provider_id=created["id"],
    )
    resp = routes_providers.delete_provider(created["id"], request)
    assert resp.status_code == 409
    assert json.loads(resp.body)["error"]["code"] == "provider_in_use"

    store.delete_model("m")  # removes the reference → delete passes
    assert routes_providers.delete_provider(created["id"], request) == {
        "deleted": created["id"]
    }
    with pytest.raises(HTTPException) as exc:
        routes_providers.delete_provider(created["id"], request)
    assert exc.value.status_code == 404


# ── models with provider ─────────────────────────────────────────────────────


def test_model_with_provider_resolution(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    provider = routes_providers.create_provider(
        ProviderPayload(
            name="box",
            base_url="http://box:11434/v1",
            api_key_env="PROVIDER_KEY_ENV",
            local=True,
        ),
        request,
    )

    created = routes_models.create_model(
        ModelPayload(
            name="llama",
            upstream_model="llama:7b",
            provider_id=provider["id"],
        ),
        request,
    )
    assert created["provider_id"] == provider["id"]
    assert created["base_url"] == "" and created["api_key_env"] == ""
    listing = routes_models.list_models(request)
    assert listing[0]["provider_id"] == provider["id"]
    assert listing[0]["provider_name"] == "box"
    assert listing[0]["upstream_model"] == "llama:7b"  # upstream visible in the listing

    with pytest.raises(HTTPException) as exc:  # nonexistent provider_id
        routes_models.create_model(
            ModelPayload(name="x", upstream_model="x", provider_id="ghost"),
            request,
        )
    assert exc.value.status_code == 404

    platform = SimpleNamespace(store=store, config=_config(tmp_path / "cfg"))
    entry = resolve_model(platform, "llama")
    assert entry is not None
    assert entry.base_url == "http://box:11434/v1"  # the PROVIDER's win
    assert entry.api_key_env == "PROVIDER_KEY_ENV"
    assert entry.upstream_model == "llama:7b"  # upstream still comes from the row

    # disabled provider ⇒ unresolvable model (404 in the proxy)
    routes_providers.patch_provider(
        provider["id"], ProviderPatch(enabled=False), request
    )
    assert resolve_model(platform, "llama") is None
    assert resolve_model(platform, None) is None  # not even as default


def test_model_without_provider_keeps_own_values(tmp_path: Path) -> None:
    """LEGACY row (created directly in the store, without provider_id) resolves with its
    own values — via route it no longer exists: POST requires a provider (v2.1)."""
    store = PlatformStore(tmp_path / "platform.db")
    store.upsert_model(
        name="legado", base_url="http://legado/v1", api_key_env="LEGADO_KEY",
        upstream_model="up-legado", input_price=1, output_price=1,
        is_default=False, enabled=True,
    )
    platform = SimpleNamespace(store=store, config=_config(tmp_path / "cfg"))
    entry = resolve_model(platform, "legado")
    assert entry is not None
    assert entry.base_url == "http://legado/v1"
    assert entry.api_key_env == "LEGADO_KEY"


# ── CRUD /admin/strategies ───────────────────────────────────────────────────


def test_strategies_get_put_validations(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    local_provider = routes_providers.create_provider(
        ProviderPayload(name="box", base_url="http://box/v1", local=True), request
    )
    # cheap/big are "cloud": legacy rows directly in the store (route requires a
    # provider in v2.1 — and here what matters is NOT having a local provider)
    for spec in ("cheap", "big"):
        store.upsert_model(
            name=spec, base_url="http://cloud/v1", api_key_env="K", upstream_model=spec,
            input_price=1, output_price=1, is_default=False, enabled=True,
        )
    routes_models.create_model(
        ModelPayload(name="llama", upstream_model="llama", provider_id=local_provider["id"]),
        request,
    )

    view = routes_models.get_strategies(request)
    assert view["strategies"][0] == {
        "id": "automatic",
        "model": None,
        "fallback": None,
        "complex_enabled": False,
        "complex_model": None,
        "source": "router_config",
    }
    assert [s["id"] for s in view["strategies"][1:]] == [
        "economy", "balanced", "performance", "local",
    ]
    assert all(s["status"] == "missing" and s["model"] is None for s in view["strategies"][1:])

    with pytest.raises(HTTPException) as exc:  # unknown id
        routes_models.put_strategy(
            "turbo", StrategyPayload(model="cheap"), request
        )
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:  # automatic is /admin/router
        routes_models.put_strategy(
            "automatic", StrategyPayload(model="cheap"), request
        )
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:  # nonexistent model
        routes_models.put_strategy("economy", StrategyPayload(model="ghost"), request)
    assert exc.value.status_code == 404
    routes_models.patch_model("big", routes_models.ModelPatch(enabled=False), request)
    with pytest.raises(HTTPException) as exc:  # disabled model
        routes_models.put_strategy("economy", StrategyPayload(model="big"), request)
    assert exc.value.status_code == 409
    routes_models.patch_model("big", routes_models.ModelPatch(enabled=True), request)

    with pytest.raises(HTTPException) as exc:  # local: model without a local provider
        routes_models.put_strategy("local", StrategyPayload(model="cheap"), request)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:  # local: cloud fallback is not valid
        routes_models.put_strategy(
            "local", StrategyPayload(model="llama", fallback="cheap"), request
        )
    assert exc.value.status_code == 409

    ok = routes_models.put_strategy("local", StrategyPayload(model="llama"), request)
    assert ok == {
        "id": "local", "model": "llama", "fallback": None, "status": "configured",
        "mode": "pinned",
    }
    routes_models.put_strategy(
        "economy", StrategyPayload(model="cheap", fallback="big"), request
    )
    view = routes_models.get_strategies(request)
    by_id = {s["id"]: s for s in view["strategies"]}
    assert by_id["economy"] == {
        "id": "economy", "model": "cheap", "fallback": "big", "status": "configured",
        "mode": "pinned",
    }

    # broken config shows up as missing (same criterion as the 503 at runtime)
    routes_models.patch_model("cheap", routes_models.ModelPatch(enabled=False), request)
    assert routes_models.get_strategies(request)["strategies"][1]["status"] == "missing"


# ── resolution by strategy in the proxy ────────────────────────────────────────


def _platform_three(tmp_path: Path, upstream: _ScriptedUpstream) -> SimpleNamespace:
    """fast (default) · cheap · big — complex router turned on to prove
    that the explicit strategy ignores the heuristic."""
    return _llm_platform(
        tmp_path,
        models=[
            {"name": "fast", "default": True},
            {"name": "cheap", "input_price": 1.0, "output_price": 1.0},
            {"name": "big", "upstream_model": "up-big"},
        ],
        upstream=upstream,
        router=RouterPayload(
            default_model="fast",
            fallback_model="big",
            complex_enabled=True,
            complex_model="big",
        ),
    )


async def test_strategy_economy_uses_row_without_heuristic(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    platform = _platform_three(tmp_path / "a", upstream)
    platform.store.set_strategy("economy", "cheap", None)

    resp = await _chat(
        platform,
        {
            "model": "strategy:economy",
            "messages": [{"role": "user", "content": "analise ```py\ndef x():```"}],
        },
    )

    assert resp.status_code == 200
    assert upstream.calls[0]["model"] == "cheap"  # the strategy row, WITHOUT heuristics
    rec = platform.quota.reconciled[0]
    assert rec["model"] == "cheap"
    assert rec["strategy"] == "economy"  # label in usage


async def test_usage_labels_automatic_and_direct(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    platform = _platform_three(tmp_path / "b", upstream)

    for body, expected in (
        ({"messages": [{"role": "user", "content": "oi"}]}, "automatic"),  # ausente
        ({"model": "auto", "messages": [{"role": "user", "content": "oi"}]}, "automatic"),
        (
            {"model": "strategy:automatic", "messages": [{"role": "user", "content": "oi"}]},
            "automatic",
        ),
        ({"model": "fast", "messages": [{"role": "user", "content": "oi"}]}, ""),
    ):
        resp = await _chat(platform, body)
        assert resp.status_code == 200
        assert platform.quota.reconciled[-1]["strategy"] == expected


async def test_strategy_row_fallback_on_500(tmp_path: Path) -> None:
    """Fallback of the ROW (not of router_config) — also gated and unique."""
    upstream = _ScriptedUpstream(
        [
            {"status": 500, "json": {"error": "boom"}},
            {"status": 500, "json": {"error": "boom"}},  # retry no mesmo modelo
            {"status": 200, "json": _UPSTREAM_OK},
        ]
    )
    platform = _platform_three(tmp_path / "c", upstream)
    platform.store.set_strategy("economy", "cheap", "fast")  # fallback DA LINHA

    resp = await _chat(
        platform,
        {"model": "strategy:economy", "messages": [{"role": "user", "content": "oi"}]},
    )

    assert resp.status_code == 200
    assert [c["model"] for c in upstream.calls] == ["cheap", "cheap", "fast"]
    rec = platform.quota.reconciled[0]
    assert rec["model"] == "fast"  # quem atendeu
    assert rec["strategy"] == "economy"  # the request's strategy does not change


async def test_strategy_without_row_fallback_ignores_router_fallback(tmp_path: Path) -> None:
    """An explicit strategy does NOT use the router_config fallback."""
    upstream = _ScriptedUpstream([{"status": 500, "json": {"error": "boom"}}])
    platform = _platform_three(tmp_path / "d", upstream)  # router fallback = big
    platform.store.set_strategy("economy", "cheap", None)

    resp = await _chat(
        platform,
        {"model": "strategy:economy", "messages": [{"role": "user", "content": "oi"}]},
    )

    assert resp.status_code == 500
    # only the retry on the same model — the row does not configure a fallback (and the pin does not escalate)
    assert [c["model"] for c in upstream.calls] == ["cheap", "cheap"]
    assert len(platform.quota.released) == 1 and platform.quota.reconciled == []


async def test_unknown_strategy_is_unknown_model(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    platform = _platform_three(tmp_path / "e", upstream)

    resp = await _chat(
        platform,
        {"model": "strategy:turbo", "messages": [{"role": "user", "content": "oi"}]},
    )

    assert resp.status_code == 404
    assert json.loads(resp.body)["error"]["code"] == "unknown_model"
    assert upstream.calls == []


async def test_strategy_unconfigured_cases(tmp_path: Path) -> None:
    """No row, deleted or disabled model ⇒ 503 — a broken config is
    visible, never silently degrades to the default."""
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    platform = _platform_three(tmp_path / "f", upstream)
    store = platform.store

    # no row AND no eligible candidate (NAIE phase 2: with candidates the policy
    # ranks — see test_naie_policies); here the only model is disabled
    empty = _llm_platform(
        tmp_path / "f0",
        models=[{"name": "off", "default": True, "enabled": False}],
        upstream=upstream,
    )
    resp = await _chat(
        empty,
        {"model": "strategy:economy", "messages": [{"role": "user", "content": "oi"}]},
    )
    assert resp.status_code == 503
    assert json.loads(resp.body)["error"]["code"] == "strategy_unconfigured"

    store.set_strategy("balanced", "ghost", None)  # a model that does not exist
    resp = await _chat(
        platform,
        {"model": "strategy:balanced", "messages": [{"role": "user", "content": "oi"}]},
    )
    assert resp.status_code == 503

    store.set_strategy("performance", "cheap", None)
    store.upsert_model(  # disables the strategy's model
        name="cheap", base_url="http://127.0.0.1:1/v1",
        api_key_env="PLATFORM_TEST_UPSTREAM_KEY", upstream_model="cheap",
        input_price=1, output_price=1, is_default=False, enabled=False,
    )
    resp = await _chat(
        platform,
        {"model": "strategy:performance", "messages": [{"role": "user", "content": "oi"}]},
    )
    assert resp.status_code == 503

    # in no case did it reserve quota or call the upstream — and it was NEVER the default
    assert upstream.calls == []
    assert platform.quota.reserved == []


async def test_local_strategy_success_and_local_fallback(tmp_path: Path) -> None:
    """local: model and fallback MUST belong to a local=1 provider; its
    fallback is also local (if configured) or there is no retry."""
    upstream = _ScriptedUpstream(
        [
            {"status": 500, "json": {"error": "boom"}},
            {"status": 500, "json": {"error": "boom"}},  # retry no mesmo modelo
            {"status": 200, "json": _UPSTREAM_OK},
        ]
    )
    platform = _llm_platform(
        tmp_path / "g",
        models=[
            {"name": "cloudcheap", "default": True},  # cloud — the "where NOT to fall"
            {"name": "llama"},
            {"name": "alpaca"},
        ],
        upstream=upstream,
        router=RouterPayload(default_model="cloudcheap", fallback_model="cloudcheap"),
    )
    store = platform.store
    box = _add_provider(store, "box", local=True)
    _amend_model(platform, "llama", box["id"])
    _amend_model(platform, "alpaca", box["id"])
    store.set_strategy("local", "llama", "alpaca")  # BOTH local

    resp = await _chat(
        platform,
        {"model": "strategy:local", "messages": [{"role": "user", "content": "oi"}]},
    )

    assert resp.status_code == 200
    assert [c["model"] for c in upstream.calls] == ["llama", "llama", "alpaca"]
    rec = platform.quota.reconciled[0]
    assert rec["model"] == "alpaca" and rec["strategy"] == "local"


async def test_local_strategy_never_falls_back_to_cloud(tmp_path: Path) -> None:
    """Privacy restriction: the cloud fallback of the row/router NEVER
    executes — not even when the config got broken after being saved."""
    upstream = _ScriptedUpstream([{"status": 500, "json": {"error": "boom"}}])
    platform = _llm_platform(
        tmp_path / "h",
        models=[
            {"name": "cloudcheap", "default": True},
            {"name": "llama"},
            {"name": "big"},
        ],
        upstream=upstream,
        router=RouterPayload(default_model="cloudcheap", fallback_model="big"),
    )
    store = platform.store
    box = _add_provider(store, "box", local=True)
    _amend_model(platform, "llama", box["id"])
    # row with a CLOUD fallback saved directly in the store — simulates a config that
    # broke later (e.g. the fallback's provider stopped being local)
    store.set_strategy("local", "llama", "cloudcheap")

    resp = await _chat(
        platform,
        {"model": "strategy:local", "messages": [{"role": "user", "content": "oi"}]},
    )

    assert resp.status_code == 500
    assert [c["model"] for c in upstream.calls] == ["llama", "llama"]  # NUNCA cloudcheap
    assert platform.quota.reconciled == []
    assert len(platform.quota.released) == 1


async def test_local_strategy_broken_is_503_never_cloud(tmp_path: Path) -> None:
    """No row / model gone / provider stopped being local ⇒ 503
    strategy_unconfigured — and the cloud default NEVER serves in its place."""
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    platform = _llm_platform(
        tmp_path / "i",
        models=[{"name": "cloudcheap", "default": True}, {"name": "llama"}],
        upstream=upstream,
        router=RouterPayload(default_model="cloudcheap"),
    )
    store = platform.store
    box = _add_provider(store, "box", local=True)

    # 1) no row at all and no local model yet (llama is cloud): the
    # local ranking is empty ⇒ 503 fail-closed (with an eligible local
    # model, the policy would choose it — see test_naie_policies)
    resp = await _chat(
        platform,
        {"model": "strategy:local", "messages": [{"role": "user", "content": "oi"}]},
    )
    assert resp.status_code == 503
    assert json.loads(resp.body)["error"]["code"] == "strategy_unconfigured"
    _amend_model(platform, "llama", box["id"])

    # 2) row points to a model that does not exist
    store.set_strategy("local", "ghost", None)
    resp = await _chat(
        platform,
        {"model": "strategy:local", "messages": [{"role": "user", "content": "oi"}]},
    )
    assert resp.status_code == 503

    # 3) provider stopped being local (toggle after saving)
    store.set_strategy("local", "llama", None)
    store.update_provider(box["id"], local=False)
    resp = await _chat(
        platform,
        {"model": "strategy:local", "messages": [{"role": "user", "content": "oi"}]},
    )
    assert resp.status_code == 503

    # the cloud default NEVER took its place — restriction, not preference
    assert upstream.calls == []
    assert platform.quota.reserved == []


# ── group gate in resolution by strategy ────────────────────────────────


async def test_group_gate_applies_to_strategy(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 500, "json": {"error": "boom"}}])
    platform = _llm_platform(
        tmp_path / "j",
        models=[{"name": "fast", "default": True}, {"name": "cheap"}],
        plan_flags={"models": ["fast"]},  # cheap DENIED to the group
        upstream=upstream,
    )
    store = platform.store
    store.set_strategy("economy", "cheap", None)

    resp = await _chat(
        platform,
        {"model": "strategy:economy", "messages": [{"role": "user", "content": "oi"}]},
    )
    assert resp.status_code == 403
    assert json.loads(resp.body)["error"]["code"] == "model_not_allowed"
    assert platform.quota.reserved == []  # denied before quota
    assert upstream.calls == []

    # fallback OF THE ROW denied to the group does not execute either
    store.set_strategy("economy", "fast", "cheap")
    resp = await _chat(
        platform,
        {"model": "strategy:economy", "messages": [{"role": "user", "content": "oi"}]},
    )
    assert resp.status_code == 500
    assert [c["model"] for c in upstream.calls] == ["fast", "fast"]  # primary + retry; the denied fallback, no


# ── usage per model × strategy ────────────────────────────────────────────


def test_usage_by_model_strategy_aggregate(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.insert_usage("u1", "llm", "fast", 10, 5, 0.01, strategy="automatic")
    store.insert_usage("u1", "llm", "fast", 20, 10, 0.02, strategy="")
    store.insert_usage("u1", "llm", "cheap", 100, 50, 0.001, strategy="economy")
    store.insert_usage("u2", "llm", "fast", 1, 1, 0.003, strategy="automatic")

    rows = store.usage_by_model_strategy()["rows"]
    key = {(r["model"], r["strategy"]): r for r in rows}
    assert set(key) == {("fast", "automatic"), ("fast", ""), ("cheap", "economy")}
    assert key[("fast", "automatic")]["calls"] == 2
    assert key[("fast", "automatic")]["input_tokens"] == 11
    assert key[("fast", "automatic")]["cost_usd"] == pytest.approx(0.013)
    assert key[("fast", "")]["calls"] == 1
    assert key[("cheap", "economy")]["output_tokens"] == 50

    only_u1 = store.usage_by_model_strategy(user_id="u1")["rows"]
    assert all(r["model"] for r in only_u1)
    assert ("fast", "automatic") in {(r["model"], r["strategy"]) for r in only_u1}
    assert sum(r["calls"] for r in only_u1) == 3  # u2's event is out


def test_admin_usage_models_route(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.insert_usage("u1", "llm", "fast", 10, 5, 0.01, strategy="automatic")
    request = _request(store, _config(tmp_path))

    view = routes_models.usage_models(request, user_id=None)
    assert set(view["rows"][0]) == {
        "model", "strategy", "calls", "input_tokens", "output_tokens", "cached_input_tokens", "cost_usd",
    }
    assert view == store.usage_by_model_strategy()


def test_quota_engine_writes_ambient_strategy(tmp_path: Path) -> None:
    """The QuotaEngine (quota.py out of scope) keeps calling insert_usage
    without knowing about strategies — the label published in USAGE_STRATEGY by the
    proxy is what insert_usage adopts; without a label, ''."""
    from nexus_platform_server.quota import QuotaEngine

    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    token = USAGE_STRATEGY.set("economy")
    try:
        engine.reconcile("u1", 0.5, 0.25, model="cheap", input_tokens=10, output_tokens=5)
    finally:
        USAGE_STRATEGY.reset(token)
    engine.reconcile("u1", 0.5, 0.25, model="cheap", input_tokens=1, output_tokens=1)

    rows = store.usage_by_model_strategy()["rows"]
    key = {(r["model"], r["strategy"]): r["calls"] for r in rows}
    assert key == {("cheap", "economy"): 1, ("cheap", ""): 1}


# ── model deletion clears strategy references ─────────────────────────


def test_delete_model_clears_strategy_references(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    for name in ("cheap", "big"):
        store.upsert_model(
            name=name, base_url="http://x/v1", api_key_env="K", upstream_model=name,
            input_price=1, output_price=1, is_default=False, enabled=True,
        )
    store.set_strategy("economy", "cheap", "big")  # big is only a fallback
    store.set_strategy("balanced", "big", None)  # big is the primary

    store.delete_model("big")

    economy = store.get_strategy("economy")
    assert economy is not None and economy["fallback"] is None  # segue configurada
    assert store.get_strategy("balanced") is None  # principal apagado = linha sai


def test_provider_create_with_empty_env_name(tmp_path: Path) -> None:
    """Regression: the dialog sends api_key_env "" (empty legacy fallback) with the
    key in the body — it used to give 422 from the env var name pattern."""
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    request.app.state.platform.auth._secret = "test-secret"  # cifra a chave
    created = routes_providers.create_provider(
        ProviderPayload(
            name="Z.AI - Coding Plan",
            base_url="https://api.z.ai/api/coding/paas/v4",
            api_key_env="",
            api_key="sk-test-123",
        ),
        request,
    )
    assert created["api_key_env"] is None
    assert created["has_key"] is True
    assert "api_key_enc" not in created
