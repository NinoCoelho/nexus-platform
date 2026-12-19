# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Model capabilities: context_window + vision, hard image filter in the
LLM proxy, spawn env (NEXUS_LLM_CONTEXT_WINDOW/NEXUS_LLM_TAGS), probe
details, estimate with image and body limit of the /api passthrough.

Hermetic: same pattern as test_models_router/test_models_v21 (real store in
tmp_path, MockTransport upstream, zero subprocesses)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from nexus_platform_server import proxy, routes_models, routes_providers
from nexus_platform_server.config import ModelEntry
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.llm_proxy import _estimate
from nexus_platform_server.routes_models import ModelPatch, ModelPayload
from nexus_platform_server.spawn_env import build_worker_env
from test_models_router import (
    RouterPayload,
    _chat,
    _config,
    _FakeAuth,
    _llm_platform,
    _request,
)
from test_models_v21 import _probe_request, _ProbeUpstream, _provider_with_key


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")


def _set(store: PlatformStore, name: str, *, vision: bool = False, ctx: int | None = None) -> None:
    store._conn.execute(
        "UPDATE models SET vision = ?, context_window = ? WHERE name = ?",
        (1 if vision else 0, ctx, name),
    )
    store._conn.commit()


IMG = [
    {"role": "user", "content": [
        {"type": "text", "text": "o que é isto?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]}
]
TXT = [{"role": "user", "content": "oi"}]


# ── schema / admin ───────────────────────────────────────────────────────────


def test_migration_adds_columns(tmp_path: Path) -> None:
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
    assert row["context_window"] is None
    assert row["vision"] == 0
    PlatformStore(db)  # idempotente


def test_admin_create_patch_round_trip(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    pid = _provider_with_key(store)
    created = routes_models.create_model(
        ModelPayload(name="m", provider_id=pid, upstream_model="up",
                     context_window=128000, vision=True), request)
    assert created["context_window"] == 128000 and created["vision"] == 1
    # PATCH without the fields preserves
    patched = routes_models.patch_model("m", ModelPatch(input_price=2.0), request)
    assert patched["context_window"] == 128000 and patched["vision"] == 1
    patched = routes_models.patch_model("m", ModelPatch(context_window=64000, vision=False), request)
    assert patched["context_window"] == 64000 and patched["vision"] == 0
    # explicit null clears
    patched = routes_models.patch_model("m", ModelPatch(context_window=None), request)
    assert patched["context_window"] is None
    listed = routes_models.list_models(request)
    assert listed[0]["context_window"] is None and listed[0]["vision"] == 0


@pytest.mark.parametrize("bad", [1023, 10_000_001])
def test_context_window_bounds(bad: int) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ModelPatch(context_window=bad)
    with pytest.raises(ValidationError):
        ModelPayload(name="m", provider_id="p", upstream_model="u", context_window=bad)


# ── probe ────────────────────────────────────────────────────────────────────


async def test_probe_returns_context_details(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    pid = _provider_with_key(store)
    upstream = _ProbeUpstream(body={"data": [
        {"id": "b", "context_length": 200000},
        {"id": "a", "context_window": 8192},
        {"id": "c", "max_context_length": 4096},
        {"id": "d"},
    ]})
    request = _probe_request(store, tmp_path, upstream)
    resp = await routes_providers.probe_models(pid, request)
    data = json.loads(resp.body)
    assert data["models"] == ["a", "b", "c", "d"]
    assert data["details"] == {
        "b": {"context_length": 200000},
        "a": {"context_length": 8192},
        "c": {"context_length": 4096},
    }


async def test_probe_returns_prices_per_mtok(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    pid = _provider_with_key(store)
    upstream = _ProbeUpstream(body={"data": [
        {"id": "a", "context_length": 1000, "pricing": {"prompt": "0.000003", "completion": "0.000015"}},
        {"id": "b", "pricing": {"prompt": "-1", "completion": "0"}},
        {"id": "c", "pricing": {"prompt": "abc"}},
    ]})
    request = _probe_request(store, tmp_path, upstream)
    data = json.loads((await routes_providers.probe_models(pid, request)).body)
    assert data["details"] == {
        "a": {"context_length": 1000, "input_price": 3.0, "output_price": 15.0},
        "b": {"output_price": 0.0},
    }


async def test_probe_without_details_keeps_contract(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    pid = _provider_with_key(store)
    request = _probe_request(store, tmp_path, _ProbeUpstream(body={"data": [{"id": "x"}]}))
    data = json.loads((await routes_providers.probe_models(pid, request)).body)
    assert data == {"models": ["x"]}


# ── spawn env ────────────────────────────────────────────────────────────────


def _spawn(platform: SimpleNamespace, tmp_path: Path, monkeypatch) -> dict[str, str]:
    monkeypatch.delenv("NEXUS_LLM_CONTEXT_WINDOW", raising=False)
    monkeypatch.delenv("NEXUS_LLM_TAGS", raising=False)
    cfg = SimpleNamespace(
        seed_skills=None, bridge_tools=[], data_dir=tmp_path, cache_dir=tmp_path / "c",
        gateway_base_url="http://gw", ipc_dir=tmp_path / "ipc", default_model=None,
    )
    user = platform.store.get_user("u1")
    return build_worker_env(
        cfg, platform.store, "u1", user,
        uds_path="/tmp/u1.sock", token="t", satellite_status=None,
    )


def test_spawn_env_min_window_and_vision(tmp_path: Path, monkeypatch) -> None:
    p = _llm_platform(tmp_path, models=[
        {"name": "a", "default": True}, {"name": "b"}, {"name": "c"}, {"name": "off"}])
    _set(p.store, "a", ctx=200000)
    _set(p.store, "b", ctx=64000, vision=True)
    _set(p.store, "c", ctx=None)  # unknown is ignored
    _set(p.store, "off", ctx=2048)
    p.store._conn.execute("UPDATE models SET enabled = 0 WHERE name = 'off'")
    p.store._conn.commit()
    env = _spawn(p, tmp_path, monkeypatch)
    assert env["NEXUS_LLM_CONTEXT_WINDOW"] == "64000"
    assert env["NEXUS_LLM_TAGS"] == "vision"


def test_spawn_env_respects_group_gate(tmp_path: Path, monkeypatch) -> None:
    p = _llm_platform(
        tmp_path, models=[{"name": "a", "default": True}, {"name": "b"}],
        plan_flags={"models": ["a"]},
    )
    _set(p.store, "a", ctx=100000)
    _set(p.store, "b", ctx=8192, vision=True)  # outside the gate
    env = _spawn(p, tmp_path, monkeypatch)
    assert env["NEXUS_LLM_CONTEXT_WINDOW"] == "100000"
    assert "NEXUS_LLM_TAGS" not in env


def test_spawn_env_unset_when_unknown(tmp_path: Path, monkeypatch) -> None:
    p = _llm_platform(tmp_path, models=[{"name": "a", "default": True}])
    monkeypatch.setenv("NEXUS_LLM_CONTEXT_WINDOW", "999")  # inherited from the gateway
    env = _spawn(p, tmp_path, monkeypatch)
    assert "NEXUS_LLM_CONTEXT_WINDOW" not in env
    assert "NEXUS_LLM_TAGS" not in env


def test_spawn_env_estimates_window_from_upstream(tmp_path: Path, monkeypatch) -> None:
    """Without a window in Admin, the one the core knows for the upstream model applies
    (glm-5.x → 200K), instead of the worker's 32K fallback."""
    p = _llm_platform(tmp_path, models=[{"name": "GLM", "default": True}])
    p.store._conn.execute("UPDATE models SET upstream_model = 'glm-5.3' WHERE name = 'GLM'")
    p.store._conn.commit()
    env = _spawn(p, tmp_path, monkeypatch)
    assert env["NEXUS_LLM_CONTEXT_WINDOW"] == "200000"
    _set(p.store, "GLM", ctx=64000)  # the registered one beats the estimated
    env = _spawn(p, tmp_path, monkeypatch)
    assert env["NEXUS_LLM_CONTEXT_WINDOW"] == "64000"


# ── vision filter ──────────────────────────────────────────────────────────


def _used(p: SimpleNamespace) -> str:
    return p.quota.reconciled[-1]["model"]


async def test_auto_swaps_to_vision_model_prefers_router_default(tmp_path: Path) -> None:
    p = _llm_platform(tmp_path, models=[
        {"name": "a", "default": True}, {"name": "b"}, {"name": "c"}],
        router=RouterPayload(default_model="a", fallback_model=None))
    _set(p.store, "b", vision=True)
    _set(p.store, "c", vision=True)
    resp = await _chat(p, {"model": "auto", "messages": IMG})
    assert resp.status_code == 200
    assert _used(p) == "b"  # default without vision -> first by name
    # router default with vision wins
    _set(p.store, "a", vision=True)
    await _chat(p, {"model": "auto", "messages": IMG})
    assert _used(p) == "a"


async def test_strategy_swaps_to_vision_model(tmp_path: Path) -> None:
    p = _llm_platform(tmp_path, models=[{"name": "a", "default": True}, {"name": "v"}])
    _set(p.store, "v", vision=True)
    p.store.set_strategy("economy", "a", None)
    resp = await _chat(p, {"model": "strategy:economy", "messages": IMG})
    assert resp.status_code == 200 and _used(p) == "v"


async def test_explicit_model_without_vision_is_422(tmp_path: Path) -> None:
    p = _llm_platform(tmp_path, models=[{"name": "a", "default": True}, {"name": "v"}])
    _set(p.store, "v", vision=True)
    resp = await _chat(p, {"model": "a", "messages": IMG})
    assert resp.status_code == 422
    assert json.loads(resp.body)["error"]["code"] == "vision_unavailable"
    assert (await _chat(p, {"model": "v", "messages": IMG})).status_code == 200


async def test_no_vision_model_is_422_and_text_unaffected(tmp_path: Path) -> None:
    p = _llm_platform(tmp_path, models=[{"name": "a", "default": True}])
    resp = await _chat(p, {"model": "auto", "messages": IMG})
    assert resp.status_code == 422
    assert json.loads(resp.body)["error"]["code"] == "vision_unavailable"
    assert p.quota.reserved == []  # nada reservado
    assert (await _chat(p, {"model": "auto", "messages": TXT})).status_code == 200


async def test_vision_respects_group_gate(tmp_path: Path) -> None:
    p = _llm_platform(tmp_path, models=[{"name": "a", "default": True}, {"name": "v"}],
                      plan_flags={"models": ["a"]})
    _set(p.store, "v", vision=True)
    resp = await _chat(p, {"model": "auto", "messages": IMG})
    assert resp.status_code == 422


async def test_fallback_without_vision_not_used_for_images(tmp_path: Path) -> None:
    from test_models_router import _ScriptedUpstream

    up = _ScriptedUpstream([{"status": 500, "json": {}}, {"status": 500, "json": {}},
                            {"status": 200, "json": {"choices": []}}])
    p = _llm_platform(tmp_path, models=[{"name": "a", "default": True}, {"name": "fb"}],
                      router=RouterPayload(default_model="a", fallback_model="fb"),
                      upstream=up)
    _set(p.store, "a", vision=True)
    resp = await _chat(p, {"model": "auto", "messages": IMG})
    assert resp.status_code == 500  # no retry on the fallback without vision
    assert [c["model"] for c in up.calls] == ["a", "a"]  # only the retry on the same model
    # with vision, the fallback applies again
    up.calls.clear()
    _set(p.store, "fb", vision=True)
    resp = await _chat(p, {"model": "auto", "messages": IMG})
    assert [c["model"] for c in up.calls] == ["a", "a", "fb"]


# ── estimativa ───────────────────────────────────────────────────────────────


def test_estimate_image_is_fixed_cost() -> None:
    entry = ModelEntry(name="m", base_url="", api_key_env="", upstream_model="m")
    big = "data:image/png;base64," + "A" * 5_000_000
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "oi"},
        {"type": "image_url", "image_url": {"url": big}},
        {"type": "input_image", "image_url": big},
    ]}]
    est_in, _, _ = _estimate({"messages": msgs}, entry)
    assert 2000 <= est_in < 2200


# ── /api passthrough: body limit ────────────────────────────────────────


class _BigReq:
    def __init__(self, headers: dict[str, str], chunks: list[bytes]) -> None:
        platform = SimpleNamespace(auth=_FakeAuth("u1", "user"), supervisor=None)
        self.app = SimpleNamespace(state=SimpleNamespace(platform=platform))
        self.headers = headers
        self._chunks = chunks

    async def stream(self):
        for c in self._chunks:
            yield c


async def test_proxy_413_by_content_length() -> None:
    req = _BigReq({"content-length": str(proxy._MAX_BODY + 1)}, [])
    resp = await proxy.proxy_to_worker("x", req)
    assert resp.status_code == 413
    assert json.loads(resp.body)["error"]["code"] == "payload_too_large"


async def test_proxy_413_by_streamed_size() -> None:
    chunk = b"x" * (8 * 1024 * 1024)
    req = _BigReq({}, [chunk] * 5)  # no Content-Length: 40 MiB
    resp = await proxy.proxy_to_worker("x", req)
    assert resp.status_code == 413
    assert json.loads(resp.body)["error"]["code"] == "payload_too_large"
