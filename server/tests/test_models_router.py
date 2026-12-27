# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Models in the DB + complexity router + fallback in the LLM proxy.

Coverage: idempotent toml seed; /admin/models CRUD with validations
(single default per promotion, delete/deactivation of the active default = 409,
api_key_env accepts only an env var NAME); resolution policy empty DB ⇒
mirrors toml, populated DB ⇒ toml ignored; deterministic router
heuristic; routing in the proxy (default/complex/explicit); single fallback
on 5xx/transport (non-stream and stream, before the first chunk); per-group
model gate intact; /api/models selector without secrets.

Hermetic: real store in tmp_path, upstream simulated with httpx.MockTransport
(per-call script) — no network or subprocess.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from nexus_platform_server import routes_models
from nexus_platform_server.auth import Principal
from nexus_platform_server.config import ModelEntry, PlatformConfig
from nexus_platform_server.db import USAGE_STRATEGY, PlatformStore
from nexus_platform_server.llm_proxy import chat_completions, resolve_model, route_is_complex
from nexus_platform_server.routes_models import (
    ModelPatch,
    ModelPayload,
    RouterPayload,
    seed_models_from_config,
)


# ── hermetic ───────────────────────────────────────────────────────────────


def _add_provider(store: PlatformStore, name: str = "box") -> str:
    """Enabled provider for the models created by route (v2.1: no
    model is born without a provider). Returns the id."""
    pid = uuid.uuid4().hex
    store.create_provider(
        provider_id=pid,
        name=name,
        base_url="https://api.x.com/v1",
        api_key_env="MY_KEY_ENV",
        local=False,
        enabled=True,
    )
    return pid


class _FakeAuth:
    def __init__(self, user_id: str = "master-1", role: str = "master") -> None:
        self.user_id, self.role = user_id, role

    def principal_from_bearer(self, _request: object) -> Principal:
        return Principal(user_id=self.user_id, role=self.role)


class _FakeQuota:
    def __init__(self) -> None:
        self.reserved: list = []
        self.reconciled: list = []
        self.released: list = []

    def check_and_reserve(self, user_id: str, plan, est_usd: float):
        self.reserved.append((user_id, plan, est_usd))
        return SimpleNamespace(allowed=True, gate=None, resets_left=0)

    def reconcile(self, user_id: str, est_usd: float, actual_usd: float, **kw) -> None:
        # The ambient label is what the real insert_usage adopts (USAGE_STRATEGY
        # published by the proxy around the reconcile) — the fake records the
        # same value so tests can assert the usage label.
        self.reconciled.append(
            {
                "user_id": user_id,
                "est": est_usd,
                "actual": actual_usd,
                "strategy": USAGE_STRATEGY.get(),
                **kw,
            }
        )

    def release(self, user_id: str, est_usd: float) -> None:
        self.released.append((user_id, est_usd))


class _FakeSupervisor:
    def __init__(self, token: str, user_id: str) -> None:
        self._tokens = {token: SimpleNamespace(user_id=user_id)}

    def get_by_token(self, token: str):
        return self._tokens.get(token)


def _config(tmp_path: Path, models: list[dict[str, Any]] | None = None) -> PlatformConfig:
    entries: dict[str, ModelEntry] = {}
    default_model: str | None = None
    for m in models or []:
        entry = ModelEntry(
            name=m["name"],
            base_url="http://127.0.0.1:1/v1",
            api_key_env="PLATFORM_TEST_UPSTREAM_KEY",
            upstream_model=m.get("model", m["name"]),
            input_price_per_mtok=float(m.get("input_price_per_mtok", 30.0)),
            output_price_per_mtok=float(m.get("output_price_per_mtok", 30.0)),
            default=bool(m.get("default", False)),
        )
        entries[entry.name] = entry
        if entry.default:
            default_model = entry.name
    if default_model is None and entries:
        default_model = next(iter(entries))
    return PlatformConfig(
        data_dir=tmp_path,
        gateway_base_url="http://127.0.0.1:18999",
        jwt_ttl_minutes=30,
        worker_idle_secs=1800,
        worker_cap=16,
        spawn_timeout_secs=10,
        sweep_secs=30,
        seed_skills=None,
        bridge_tools=[],
        default_model=default_model,
        models=entries,
    )


def _request(store: PlatformStore, config: PlatformConfig, **platform_extra: object):
    platform = SimpleNamespace(store=store, config=config, auth=_FakeAuth())
    for key, value in platform_extra.items():
        setattr(platform, key, value)
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(platform=platform)))


def _user_request(store: PlatformStore, config: PlatformConfig, **extra: object):
    """Request authenticated as ordinary user u1 (for /api/models)."""
    platform = SimpleNamespace(store=store, config=config, auth=_FakeAuth("u1", "user"))
    for key, value in extra.items():
        setattr(platform, key, value)
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(platform=platform)))


class _ScriptedUpstream:
    """OpenAI-compat upstream simulated via MockTransport; each call consumes
    one step of the script: {"status": n, "json": {...}} | {"sse": [chunks]} |
    {"transport": True}."""

    def __init__(self, script: list[dict[str, Any]], key: str = "up-stream-key") -> None:
        self.script = script
        self.calls: list[dict[str, Any]] = []
        self._key = key

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        step = self.script[min(len(self.calls), len(self.script) - 1)]
        self.calls.append(
            {
                "model": body.get("model"),
                "stream": body.get("stream"),
                "auth": request.headers.get("authorization", ""),
            }
        )
        assert request.headers.get("authorization") == f"Bearer {self._key}"
        if step.get("transport"):
            raise httpx.ConnectError("boom", request=request)
        if step.get("broken_stream"):
            return httpx.Response(200, content=_broken_stream())
        if "sse" in step:
            # AsyncByteStream is required for send(stream=True) on AsyncClient
            async def sse_stream():
                for chunk in step["sse"]:
                    yield chunk

            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, content=sse_stream()
            )
        return httpx.Response(step["status"], json=step.get("json", {}))


def _sse(*frames: dict[str, Any]) -> list[bytes]:
    out = [f"data: {json.dumps(f)}\n\n".encode("utf-8") for f in frames]
    out.append(b"data: [DONE]\n\n")
    return out


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # The proxy injects Authorization from the env name — the fake upstream checks for the right key.
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")


async def _broken_stream():
    """Stream that dies AFTER the first chunk (200 headers already went out)."""
    yield b'data: {"choices": [{"delta": {"content": "par"}}]}\n\n'
    raise httpx.ReadError("mid-stream cut")


class _LLMRequest:
    def __init__(
        self, platform: SimpleNamespace, body: dict[str, Any], token: str = "tok-1"
    ) -> None:
        self.app = SimpleNamespace(state=SimpleNamespace(platform=platform))
        self.headers = {"authorization": f"Bearer {token}"}
        self._body = body

    async def json(self) -> dict[str, Any]:
        return self._body


def _llm_platform(
    tmp_path: Path,
    *,
    models: list[dict[str, Any]],
    plan_flags: dict[str, Any] | None = None,
    upstream: _ScriptedUpstream | None = None,
    router: RouterPayload | None = None,
) -> SimpleNamespace:
    """Real store with user u1 in group g1 (+ optional flags) and the
    models catalog in the DB."""
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan(
        "g1", "team", None, 25, 0, 20, "pool", json.dumps(plan_flags or {}, ensure_ascii=False)
    )
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    for m in models:
        store.upsert_model(
            name=m["name"],
            base_url=m.get("base_url", "http://127.0.0.1:1/v1"),
            api_key_env="PLATFORM_TEST_UPSTREAM_KEY",
            upstream_model=m.get("upstream_model", m["name"]),
            input_price=float(m.get("input_price", 30.0)),
            output_price=float(m.get("output_price", 30.0)),
            is_default=bool(m.get("default", False)),
            enabled=bool(m.get("enabled", True)),
        )
    if router is not None:
        store.set_router_config(
            default_model=router.default_model,
            fallback_model=router.fallback_model,
            complex_enabled=router.complex_enabled,
            complex_model=router.complex_model,
        )
    config = _config(tmp_path / "cfg", models=[{"name": n} for n in ("toml-only",)])
    upstream = upstream or _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    return SimpleNamespace(
        store=store,
        config=config,
        quota=_FakeQuota(),
        supervisor=_FakeSupervisor("tok-1", "u1"),
        upstream_client=upstream.client(),
    )


_UPSTREAM_OK = {
    "choices": [{"message": {"role": "assistant", "content": "ok"}}],
    "usage": {"prompt_tokens": 10, "completion_tokens": 20},
}


async def _chat(platform: SimpleNamespace, body: dict[str, Any]):
    return await chat_completions(_LLMRequest(platform, body))


# ── boot seed ─────────────────────────────────────────────────────────────


def test_seed_materializes_toml_and_is_idempotent(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    config = _config(
        tmp_path,
        models=[
            {"name": "m1", "default": True},
            {"name": "m2", "model": "up-m2", "input_price_per_mtok": 5.0},
        ],
    )
    assert seed_models_from_config(config, store) == 2
    assert seed_models_from_config(config, store) == 0  # idempotente

    rows = {r["name"]: r for r in store.list_models()}
    assert set(rows) == {"m1", "m2"}
    assert rows["m1"]["is_default"] == 1 and rows["m1"]["enabled"] == 1
    assert rows["m2"]["is_default"] == 0
    assert rows["m2"]["upstream_model"] == "up-m2"
    assert rows["m2"]["input_price"] == pytest.approx(5.0)


def test_seed_without_default_flag_promotes_first(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    config = _config(tmp_path, models=[{"name": "a"}, {"name": "b"}])
    seed_models_from_config(config, store)
    defaults = [r["name"] for r in store.list_models() if r["is_default"]]
    assert defaults == ["a"]  # same criterion as config.default_model (first)


def test_seed_skips_populated_db(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.upsert_model(
        name="db-model", base_url="http://x/v1", api_key_env="K", upstream_model="db-model",
        input_price=1, output_price=1, is_default=True, enabled=True,
    )
    config = _config(tmp_path, models=[{"name": "m1", "default": True}])
    assert seed_models_from_config(config, store) == 0
    assert [r["name"] for r in store.list_models()] == ["db-model"]


# ── CRUD /admin/models ───────────────────────────────────────────────────────


def test_model_crud_create_patch_delete(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    provider_id = _add_provider(store)

    created = routes_models.create_model(
        ModelPayload(
            name="m1", provider_id=provider_id, upstream_model="up-m1", is_default=True
        ),
        request,
    )
    assert created["is_default"] == 1 and created["enabled"] == 1
    assert created["provider_id"] == provider_id
    assert created["base_url"] == ""  # the provider owns the upstream values

    with pytest.raises(HTTPException) as exc:
        routes_models.create_model(
            ModelPayload(name="m1", provider_id=provider_id, upstream_model="up"),
            request,
        )
    assert exc.value.status_code == 409  # nome duplicado

    # partial PATCH: only price — the rest untouched (missing provider_id = keeps)
    patched = routes_models.patch_model("m1", ModelPatch(input_price=7.5), request)
    assert patched["input_price"] == pytest.approx(7.5)
    assert patched["provider_id"] == provider_id
    assert patched["is_default"] == 1

    m2 = routes_models.create_model(
        ModelPayload(name="m2", provider_id=provider_id, upstream_model="up2"), request
    )
    assert m2["is_default"] == 0

    # delete of the ACTIVE default fails 409; of the non-default passes
    with pytest.raises(HTTPException) as exc:
        routes_models.delete_model("m1", request)
    assert exc.value.status_code == 409
    assert routes_models.delete_model("m2", request) == {"deleted": "m2"}
    with pytest.raises(HTTPException) as exc:
        routes_models.delete_model("m2", request)
    assert exc.value.status_code == 404


def test_default_is_unique_by_promotion(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    provider_id = _add_provider(store)
    for name in ("m1", "m2"):
        routes_models.create_model(
            ModelPayload(
                name=name, provider_id=provider_id, upstream_model=name, is_default=True
            ),
            request,
        )
    rows = {r["name"]: r["is_default"] for r in store.list_models()}
    assert rows == {"m1": 0, "m2": 1}  # last promotion wins, a single default

    # PATCH re-promove
    routes_models.patch_model("m1", ModelPatch(is_default=True), request)
    rows = {r["name"]: r["is_default"] for r in store.list_models()}
    assert rows == {"m1": 1, "m2": 0}


def test_create_rejects_reserved_name_and_requires_provider(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    provider_id = _add_provider(store)

    with pytest.raises(ValidationError):  # provider_id OBRIGATÓRIO (v2.1 → 422)
        ModelPayload(name="m1", upstream_model="up")
    with pytest.raises(HTTPException) as exc:  # nonexistent provider
        routes_models.create_model(
            ModelPayload(name="m1", provider_id="ghost", upstream_model="up"), request
        )
    assert exc.value.status_code == 404
    store.update_provider(provider_id, enabled=False)
    with pytest.raises(HTTPException) as exc:  # disabled provider → 422
        routes_models.create_model(
            ModelPayload(name="m1", provider_id=provider_id, upstream_model="up"), request
        )
    assert exc.value.status_code == 422
    store.update_provider(provider_id, enabled=True)
    with pytest.raises(HTTPException) as exc:  # name reserved for the router
        routes_models.create_model(
            ModelPayload(name="auto", provider_id=provider_id, upstream_model="up"),
            request,
        )
    assert exc.value.status_code == 409


def test_patch_cannot_disable_or_demote_only_default(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    provider_id = _add_provider(store)
    routes_models.create_model(
        ModelPayload(
            name="m1", provider_id=provider_id, upstream_model="up", is_default=True
        ),
        request,
    )
    with pytest.raises(HTTPException) as exc:
        routes_models.patch_model("m1", ModelPatch(enabled=False), request)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        routes_models.patch_model("m1", ModelPatch(is_default=False), request)
    assert exc.value.status_code == 409

    # with another enabled default, demoting/deactivating passes
    routes_models.create_model(
        ModelPayload(
            name="m2", provider_id=provider_id, upstream_model="up2", is_default=True
        ),
        request,
    )
    assert routes_models.patch_model("m1", ModelPatch(enabled=False), request)["enabled"] == 0


# ── /admin/router ────────────────────────────────────────────────────────────


def test_router_get_put_and_validation(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    provider_id = _add_provider(store)
    for name in ("fast", "big"):
        routes_models.create_model(
            ModelPayload(name=name, provider_id=provider_id, upstream_model=name), request
        )
    assert routes_models.get_router(request) == {
        "default_model": None,
        "fallback_model": None,
        "complex_enabled": False,
        "complex_model": None,
    }

    with pytest.raises(HTTPException) as exc:
        routes_models.put_router(
            RouterPayload(default_model="ghost", complex_enabled=True, complex_model="big"), request
        )
    assert exc.value.status_code == 404  # nonexistent reference

    routes_models.patch_model("big", ModelPatch(enabled=False), request)
    with pytest.raises(HTTPException) as exc:
        routes_models.put_router(
            RouterPayload(default_model="fast", complex_enabled=True, complex_model="big"), request
        )
    assert exc.value.status_code == 409  # disabled reference

    payload = RouterPayload(
        default_model="fast", fallback_model="fast", complex_enabled=True, complex_model="big"
    )
    routes_models.patch_model("big", ModelPatch(enabled=True), request)
    assert routes_models.put_router(payload, request) == {
        "default_model": "fast",
        "fallback_model": "fast",
        "complex_enabled": True,
        "complex_model": "big",
    }
    assert routes_models.get_router(request) == routes_models.put_router(payload, request)


def test_delete_model_clears_router_references(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    provider_id = _add_provider(store)
    routes_models.create_model(
        ModelPayload(
            name="main", provider_id=provider_id, upstream_model="main", is_default=True
        ),
        request,
    )
    routes_models.create_model(
        ModelPayload(name="spare", provider_id=provider_id, upstream_model="spare"), request
    )
    routes_models.put_router(RouterPayload(default_model="main", fallback_model="spare"), request)
    routes_models.delete_model("spare", request)
    assert routes_models.get_router(request)["fallback_model"] is None


# ── resolution: empty DB ⇒ toml; populated DB ⇒ DB is the truth ─────────────────


def test_empty_db_mirrors_toml(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    config = _config(
        tmp_path,
        models=[{"name": "m1", "default": True, "input_price_per_mtok": 30.0}, {"name": "m2"}],
    )
    platform = SimpleNamespace(store=store, config=config)
    assert resolve_model(platform, "m1") is config.models["m1"]
    assert resolve_model(platform, None) is config.models["m1"]  # toml default
    # LEGACY SEMANTICS preserved in the mirror: unknown name falls to the default
    # (config.model as always) — the strict path is the populated DB's.
    assert resolve_model(platform, "ghost") is config.models["m1"]


def test_populated_db_is_source_of_truth_toml_ignored(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    config = _config(
        tmp_path,
        models=[{"name": "m1", "input_price_per_mtok": 30.0}, {"name": "m2", "default": True}],
    )
    store.upsert_model(
        name="m1", base_url="http://db/v1", api_key_env="DB_KEY", upstream_model="db-m1",
        input_price=10, output_price=20, is_default=True, enabled=True,
    )
    platform = SimpleNamespace(store=store, config=config)
    # m2 exists ONLY in the toml — a populated DB ignores the toml
    assert resolve_model(platform, "m2") is None
    # m1 resolves from the DB, with the DB prices (not the toml's)
    entry = resolve_model(platform, "m1")
    assert entry is not None
    assert entry.api_key_env == "DB_KEY"
    assert entry.input_price_per_mtok == pytest.approx(10.0)
    # None/auto → the DB default (new construction, compare by fields)
    default = resolve_model(platform, None)
    assert default is not None and default.name == "m1" and default.api_key_env == "DB_KEY"
    assert resolve_model(platform, "auto") is not None


def test_disabled_model_does_not_resolve(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    config = _config(tmp_path, models=[])
    store.upsert_model(
        name="m1", base_url="http://db/v1", api_key_env="K", upstream_model="m1",
        input_price=1, output_price=1, is_default=True, enabled=False,
    )
    platform = SimpleNamespace(store=store, config=config)
    assert resolve_model(platform, "m1") is None
    assert resolve_model(platform, None) is None


# ── router heuristic ───────────────────────────────────────────────────


def test_heuristic_fixed_cases() -> None:
    user = lambda t: [{"role": "user", "content": t}]  # noqa: E731

    assert route_is_complex(user("escreva:\n```python\nprint(1)\n```")) is True  # fence
    assert route_is_complex(user("def soma(a, b): return a + b")) is True  # declaration
    assert route_is_complex(user("veja src/app/routes/auth.py")) is True  # path
    assert route_is_complex(user("analise o trade-off desta arquitetura")) is True  # analysis
    assert route_is_complex(user("por que falhou?")) is True
    assert route_is_complex(user("x" * 2001)) is True  # prompt longo

    assert route_is_complex(user("oi")) is False
    assert route_is_complex(user("bom dia, tudo bem?")) is False
    assert route_is_complex([]) is False
    assert route_is_complex(None) is False
    # "definidamente" is NOT a def declaration
    assert route_is_complex(user("definidamente, quero o relatório")) is False


# ── routing in the proxy ──────────────────────────────────────────────────


def _models_two() -> list[dict[str, Any]]:
    return [
        {"name": "fast", "default": True},
        {"name": "big", "upstream_model": "up-big"},
    ]


async def test_router_disabled_uses_default(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    # router_config with default and NO complex: the admin's default wins (without any
    # router_config, the NAIE phase 2 policies are the ones that choose — see
    # test_naie_policies)
    platform = _llm_platform(
        tmp_path / "a",
        models=_models_two(),
        upstream=upstream,
        router=RouterPayload(default_model="fast"),
    )

    resp = await _chat(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert len(upstream.calls) == 1
    assert upstream.calls[0]["model"] == "fast"  # router default, no complex


async def test_router_routes_code_to_complex_and_chat_to_default(tmp_path: Path) -> None:
    for tag in ("b", "c"):
        upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
        platform = _llm_platform(
            tmp_path / tag,
            models=_models_two(),
            upstream=upstream,
            router=RouterPayload(
                default_model="fast", complex_enabled=True, complex_model="big"
            ),
        )
        if tag == "b":
            body = {"messages": [{"role": "user", "content": "refatore este def calc(): ..."}]}
        else:
            body = {"messages": [{"role": "user", "content": "oi"}], "model": "auto"}
        resp = await _chat(platform, body)
        assert resp.status_code == 200
        expected = "up-big" if tag == "b" else "fast"
        assert upstream.calls[0]["model"] == expected


async def test_explicit_model_bypasses_router(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    platform = _llm_platform(
        tmp_path / "d",
        models=_models_two(),
        upstream=upstream,
        router=RouterPayload(default_model="fast", complex_enabled=True, complex_model="big"),
    )

    resp = await _chat(
        platform,
        {"model": "fast", "messages": [{"role": "user", "content": "analise ```py``` def x()"}]},
    )

    assert resp.status_code == 200
    assert upstream.calls[0]["model"] == "fast"  # explicit is never re-routed


async def test_router_target_missing_falls_back_to_default(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    platform = _llm_platform(
        tmp_path / "e",
        models=_models_two(),
        upstream=upstream,
        router=RouterPayload(default_model="ghost", complex_enabled=True, complex_model=None),
    )

    resp = await _chat(platform, {"messages": [{"role": "user", "content": "analise isso"}]})

    assert resp.status_code == 200
    assert upstream.calls[0]["model"] == "fast"  # invalid target → default


# ── per-group model gate (intact) ───────────────────────────────────────


async def test_group_gate_still_applies_to_db_models(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}])
    platform = _llm_platform(
        tmp_path / "f", models=_models_two(), plan_flags={"models": ["fast"]}, upstream=upstream
    )

    denied = await _chat(
        platform, {"model": "big", "messages": [{"role": "user", "content": "oi"}]}
    )
    assert denied.status_code == 403
    assert json.loads(denied.body)["error"]["code"] == "model_not_allowed"
    assert platform.quota.reserved == []  # denied before quota
    assert upstream.calls == []

    allowed = await _chat(
        platform, {"model": "fast", "messages": [{"role": "user", "content": "oi"}]}
    )
    assert allowed.status_code == 200
    assert len(platform.quota.reserved) == 1


# ── fallback in the proxy ────────────────────────────────────────────────


def _fallback_models() -> list[dict[str, Any]]:
    return [
        {"name": "primary", "default": True, "input_price": 30.0, "output_price": 30.0},
        {"name": "backup", "input_price": 10.0, "output_price": 20.0},
    ]


async def test_fallback_retries_once_on_500(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream(
        [
            {"status": 500, "json": {"error": "boom"}},
            {"status": 500, "json": {"error": "boom"}},  # retry on the same model
            {"status": 200, "json": _UPSTREAM_OK},
        ]
    )
    platform = _llm_platform(
        tmp_path / "g",
        models=_fallback_models(),
        upstream=upstream,
        router=RouterPayload(default_model="primary", fallback_model="backup"),
    )

    resp = await _chat(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert len(upstream.calls) == 3  # primary, retry on the same model, ONE fallback
    assert [c["model"] for c in upstream.calls] == ["primary", "primary", "backup"]
    rec = platform.quota.reconciled[0]
    assert rec["model"] == "backup"
    # FALLBACK prices: (10*10 + 20*20)/1e6 — the single reservation was the primary's
    assert rec["actual"] == pytest.approx((10 * 10 + 20 * 20) / 1e6)
    assert rec["est"] > rec["actual"]
    assert platform.quota.released == []


async def test_fallback_retries_on_transport_error(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream(
        [{"transport": True}, {"transport": True}, {"status": 200, "json": _UPSTREAM_OK}]
    )
    platform = _llm_platform(
        tmp_path / "h",
        models=_fallback_models(),
        upstream=upstream,
        router=RouterPayload(default_model="primary", fallback_model="backup"),
    )

    resp = await _chat(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert [c["model"] for c in upstream.calls] == ["primary", "primary", "backup"]


async def test_no_fallback_on_4xx_or_without_config(tmp_path: Path) -> None:
    # 400 is not eligible — passes straight through even with a fallback configured
    upstream = _ScriptedUpstream([{"status": 400, "json": {"error": "bad"}}])
    platform = _llm_platform(
        tmp_path / "i",
        models=_fallback_models(),
        upstream=upstream,
        router=RouterPayload(default_model="primary", fallback_model="backup"),
    )
    resp = await _chat(platform, {"messages": [{"role": "user", "content": "oi"}]})
    assert resp.status_code == 400
    assert len(upstream.calls) == 1
    assert platform.quota.released == [("u1", platform.quota.reserved[0][2])]

    # 500 without a configured fallback — old behavior
    upstream2 = _ScriptedUpstream([{"status": 500, "json": {"error": "boom"}}])
    # one-model catalog: without router_config the policies ranking also
    # offers the next eligible as a fallback, so only one model = no retry
    platform2 = _llm_platform(
        tmp_path / "j", models=_fallback_models()[:1], upstream=upstream2
    )
    resp2 = await _chat(platform2, {"messages": [{"role": "user", "content": "oi"}]})
    assert resp2.status_code == 500
    assert len(upstream2.calls) == 2  # no fallback: only the retry on the same model
    assert len(platform2.quota.released) == 1 and platform2.quota.reconciled == []


async def test_fallback_never_more_than_once(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 500, "json": {"error": "boom"}}])  # sempre 500
    platform = _llm_platform(
        tmp_path / "k",
        models=_fallback_models(),
        upstream=upstream,
        router=RouterPayload(default_model="primary", fallback_model="backup"),
    )

    resp = await _chat(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 500
    assert len(upstream.calls) == 3  # primary + ONE retry + ONE fallback — never more
    assert len(platform.quota.released) == 1 and platform.quota.reconciled == []


async def test_fallback_denied_by_group_does_not_retry(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 500, "json": {"error": "boom"}}])
    platform = _llm_platform(
        tmp_path / "l",
        models=_fallback_models(),
        plan_flags={"models": ["primary"]},  # backup DENIED to the group
        upstream=upstream,
        router=RouterPayload(default_model="primary", fallback_model="backup"),
    )

    resp = await _chat(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 500
    assert [c["model"] for c in upstream.calls] == ["primary", "primary"]  # backup negado nunca executa


async def test_stream_fallback_before_first_chunk(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream(
        [
            {"status": 500, "json": {"error": "boom"}},
            {"status": 500, "json": {"error": "boom"}},  # retry on the same model
            {
                "sse": _sse(
                    {"choices": [{"delta": {"content": "olá"}}]},
                    {
                        "choices": [{"delta": {}}],
                        "usage": {"prompt_tokens": 7, "completion_tokens": 3},
                    },
                )
            },
        ]
    )
    platform = _llm_platform(
        tmp_path / "m",
        models=_fallback_models(),
        upstream=upstream,
        router=RouterPayload(default_model="primary", fallback_model="backup"),
    )

    resp = await _chat(
        platform, {"stream": True, "messages": [{"role": "user", "content": "oi"}]}
    )

    assert resp.status_code == 200
    body = b""
    async for chunk in resp.body_iterator:
        body += chunk
    assert b'ol\\u00e1' in body  # json.dumps escapes non-ASCII
    assert body.count(b"data:") == 3  # 2 frames + [DONE] — no duplication
    assert len(upstream.calls) == 3
    assert upstream.calls[2]["stream"] is True
    rec = platform.quota.reconciled[0]
    assert rec["model"] == "backup"
    assert rec["actual"] == pytest.approx((7 * 10 + 3 * 20) / 1e6)  # stream usage


async def test_stream_failure_after_200_does_not_retry(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream(
        [{"broken_stream": True}, {"sse": _sse({"choices": [{"delta": {}}], "usage": {}})}]
    )
    platform = _llm_platform(
        tmp_path / "n",
        models=_fallback_models(),
        upstream=upstream,
        router=RouterPayload(default_model="primary", fallback_model="backup"),
    )

    resp = await _chat(
        platform, {"stream": True, "messages": [{"role": "user", "content": "oi"}]}
    )

    assert resp.status_code == 200  # headers already went out — no retry possible
    chunks = []
    with pytest.raises(httpx.ReadError):
        async for chunk in resp.body_iterator:
            chunks.append(chunk)
    assert len(chunks) == 1  # the client already received 1 chunk; nothing was resent
    assert len(upstream.calls) == 1  # NENHUMA segunda tentativa
    assert platform.quota.reconciled == []
    assert len(platform.quota.released) == 1  # reservation released as before


# ── user selector (/api/models) ─────────────────────────────────────────


def test_api_models_enabled_and_group_filtered_no_secrets(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan(
        "g1", "team", None, 25, 0, 20, "pool", json.dumps({"models": ["m1", "m2"]})
    )
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    for m in (
        {"name": "m1", "default": True},
        {"name": "m2", "enabled": False},  # allowed by the group but DISABLED
        {"name": "m3"},  # enabled but OUTSIDE the group list
    ):
        store.upsert_model(
            name=m["name"], base_url="https://api.x.com/v1", api_key_env="SECRET_KEY_ENV",
            upstream_model=m["name"], input_price=1, output_price=1,
            is_default=bool(m.get("default")), enabled=bool(m.get("enabled", True)),
        )
    config = _config(tmp_path, models=[{"name": "toml-only", "default": True}])
    request = _user_request(store, config)

    view = routes_models.list_my_models(request)
    assert view == {
        "strategies": ["automatic", "economy", "balanced", "performance", "local"],
        "models": [{"name": "m1", "default": True, "default_plan": False, "default_execute": False, "tools_ok": None}],
        # economy/balanced/performance have a candidate (m1) ⇒ policy mode; local does not
        "unconfigured": ["local"],
    }
    serialized = json.dumps(view)
    assert "SECRET_KEY_ENV" not in serialized and "base_url" not in serialized


def test_api_models_empty_group_flag_means_all_enabled(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan("g1", "team", None, 25, 0, 20, "pool", "{}")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    for name in ("m1", "m2"):
        store.upsert_model(
            name=name, base_url="https://api.x.com/v1", api_key_env="K", upstream_model=name,
            input_price=1, output_price=1, is_default=(name == "m1"), enabled=True,
        )
    request = _user_request(store, _config(tmp_path))
    assert routes_models.list_my_models(request) == {
        "strategies": ["automatic", "economy", "balanced", "performance", "local"],
        "models": [
            {"name": "m1", "default": True, "default_plan": False, "default_execute": False, "tools_ok": None},
            {"name": "m2", "default": False, "default_plan": False, "default_execute": False, "tools_ok": None},
        ],
        "unconfigured": ["local"],  # the others run by policy (no pinned model)
    }


def test_api_models_flags_unconfigured_strategies(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan(
        "g1", "team", None, 25, 0, 20, "pool", json.dumps({"models": ["m1"]})
    )
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    for name, enabled in (("m1", True), ("m2", True), ("off", False)):
        store.upsert_model(
            name=name, base_url="https://api.x.com/v1", api_key_env="K", upstream_model=name,
            input_price=1, output_price=1, is_default=(name == "m1"), enabled=enabled,
        )
    store.set_strategy("economy", "m1", None)  # ok
    store.set_strategy("balanced", "off", None)  # desabilitado
    store.set_strategy("performance", "m2", None)  # outside the group gate
    request = _user_request(store, _config(tmp_path))
    view = routes_models.list_my_models(request)
    assert view["unconfigured"] == ["balanced", "performance", "local"]


def test_model_errors_carry_stable_codes_for_the_ui(tmp_path: Path) -> None:
    """i18n: the UI translates by `code`, never by the `detail` text."""
    from nexus_platform_server.errors import ApiProblem

    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path))
    provider_id = _add_provider(store)

    def code_of(fn, *args):  # type: ignore[no-untyped-def]
        with pytest.raises(ApiProblem) as exc:
            fn(*args)
        return exc.value.code, exc.value.params, exc.value.status_code

    mk = lambda **kw: ModelPayload(provider_id=provider_id, upstream_model="up", **kw)  # noqa: E731
    assert code_of(routes_models.create_model, mk(name="auto"), request) == (
        "name_reserved", {"name": "auto"}, 409)
    assert code_of(routes_models.create_model, mk(name="strategy:x"), request)[0] == "name_reserved_strategy"
    assert code_of(
        routes_models.create_model,
        ModelPayload(name="m0", provider_id="ghost", upstream_model="up"), request,
    )[0] == "provider_not_found"
    routes_models.create_model(mk(name="m1", is_default=True), request)
    assert code_of(routes_models.create_model, mk(name="m1"), request)[0] == "model_exists"
    assert code_of(routes_models.delete_model, "m1", request)[0] == "default_active"
    assert code_of(routes_models.delete_model, "nope", request) == (
        "model_not_found", {"name": "nope"}, 404)


async def test_api_problem_http_body_shape() -> None:
    import httpx
    from fastapi import FastAPI

    from nexus_platform_server.errors import ApiProblem, api_problem_handler

    app = FastAPI()
    app.add_exception_handler(ApiProblem, api_problem_handler)  # type: ignore[arg-type]

    @app.get("/x")
    def _x() -> None:
        raise ApiProblem(409, "model already exists", code="model_exists", params={"name": "m"})

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/x")
    assert r.status_code == 409
    assert r.json() == {"detail": "model already exists", "code": "model_exists", "params": {"name": "m"}}
