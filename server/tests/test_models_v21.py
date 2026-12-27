# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Models v2.1 (§7.5) — key in the provider record, upstream_model and probe.

Coverage: `providers.api_key_enc` (Fernet-encrypted by the gateway, plaintext
NEVER in a response/readable DB/log; has_key in listings; PATCH null/"" —
null leaves it unchanged, "" removes); auth resolution in the proxy (decrypted
provider key > legacy env > NO Authorization for a provider without a key; provider
wins over the row's values); logical name × upstream_model (upstream receives
the upstream_model, usage records the LOGICAL NAME); model POST/PATCH without a
provider is rejected (422/404); boot migration (legacy rows get
providers derived by (base_url, api_key_env), once per group,
idempotent, reuse and collision suffix); provider model probe
(ok sorted, upstream 401, network down, empty base_url, 404 unknown) —
errors never echo the key.

Hermetic: same pattern as test_models_v2.py — real store in tmp_path,
upstream simulated with httpx.MockTransport, zero subprocesses.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from nexus_platform_server import routes_models, routes_providers
from nexus_platform_server.auth import Principal
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.llm_proxy import resolve_model
from nexus_platform_server.routes_models import ModelPatch, ModelPayload
from nexus_platform_server.routes_providers import ProviderPatch, ProviderPayload
from nexus_platform_server.security import decrypt_secret, encrypt_secret
from test_models_router import (
    _UPSTREAM_OK,
    _config,
    _llm_platform,
    _request,
)


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # Legacy path (env) — the fake upstream demands the right key when used.
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")

# Gateway secret in the tests — encrypts the provider keys (fake, obvious).
SECRET = "gateway-test-secret"

UPSTREAM_OK = _UPSTREAM_OK


class _AuthWithSecret:
    """Fake auth of the routes + the gateway secret (v2.1 decrypts the provider's
    key with it) — replaces _FakeAuth when the route uses a key."""

    def __init__(self, secret: str = SECRET) -> None:
        self._secret = secret

    def principal_from_bearer(self, _request: object) -> Principal:
        return Principal(user_id="master-1", role="master")


def _with_auth(platform: SimpleNamespace) -> SimpleNamespace:
    """The platform in the proxy tests has no AuthService — v2.1 decrypts the
    provider's key with the gateway secret: injects a fake with the same
    secret used to encrypt."""
    platform.auth = SimpleNamespace(_secret=SECRET)
    return platform


class _RecordingUpstream:
    """Upstream that RECORDS model + Authorization of each call and answers
    200. expect_key=str ⇒ demands the exact Bearer; None ⇒ demands the ABSENCE of the
    header (a provider without a key does not send Authorization)."""

    def __init__(self, *, expect_key: str | None = None, expect_absent: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self._expect_key = expect_key
        self._expect_absent = expect_absent

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        auth = request.headers.get("authorization", "")
        self.calls.append({"model": body.get("model"), "auth": auth})
        if self._expect_absent:
            assert auth == "", "nenhuma Authorization deveria ter sido enviada"
        elif self._expect_key is not None:
            assert auth == f"Bearer {self._expect_key}"
        return httpx.Response(200, json=UPSTREAM_OK)


class _ProbeUpstream:
    """Fake provider GET /models: status/json from the script, records the received
    auth header; fail=True raises ConnectError (network down)."""

    def __init__(
        self,
        *,
        status: int = 200,
        body: Any = None,
        fail: bool = False,
        expect_key: str | None = None,
        expect_absent: bool = False,
    ) -> None:
        self.status = status
        self.body = body if body is not None else {"data": []}
        self.fail = fail
        self.expect_key = expect_key
        self.expect_absent = expect_absent
        self.seen_auth: str | None = None

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.seen_auth = request.headers.get("authorization", "")
        if self.expect_absent:
            assert self.seen_auth == ""
        elif self.expect_key is not None:
            assert self.seen_auth == f"Bearer {self.expect_key}"
        if self.fail:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(self.status, json=self.body)


def _probe_request(store: PlatformStore, tmp_path: Path, upstream: Any):
    """Route request with secret and MockTransport client — hermetic."""
    return _request(
        store,
        _config(tmp_path),
        upstream_client=upstream.client(),
        auth=_AuthWithSecret(),
    )


def _provider_with_key(
    store: PlatformStore,
    *,
    name: str = "z.ai",
    base_url: str = "https://z.ai/api/v1",
    api_key_env: str | None = None,
    key: str | None = None,
    enabled: bool = True,
    local: bool = False,
) -> str:
    pid = uuid.uuid4().hex
    store.create_provider(
        provider_id=pid,
        name=name,
        base_url=base_url,
        api_key_env=api_key_env,
        local=local,
        enabled=enabled,
        api_key_enc=encrypt_secret(SECRET, key) if key else None,
    )
    return pid


def _amend(
    platform: SimpleNamespace,
    name: str,
    provider_id: str,
    *,
    upstream_model: str | None = None,
    default: bool = False,
    row_env: str = "",
) -> None:
    platform.store.upsert_model(
        name=name,
        base_url="",
        api_key_env=row_env,
        upstream_model=upstream_model or name,
        input_price=1.0,
        output_price=1.0,
        is_default=default,
        enabled=True,
        provider_id=provider_id,
    )


# ── migration of the api_key_enc column ───────────────────────────────────────────


def test_store_migration_adds_api_key_enc(tmp_path: Path) -> None:
    """Legacy DB without the column migrates idempotently (same pattern as the
    provider_id/strategy migration)."""
    db = tmp_path / "platform.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE providers(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL,"
        " base_url TEXT, api_key_env TEXT, local INTEGER NOT NULL DEFAULT 0,"
        " enabled INTEGER NOT NULL DEFAULT 1, updated_at TEXT)"
    )
    conn.execute(
        "INSERT INTO providers VALUES('p1','velho','http://x/v1','K',0,1,'t')"
    )
    conn.commit()
    conn.close()

    store = PlatformStore(db)
    PlatformStore(db)  # segunda passada — no-op
    provider = store.get_provider("p1")
    assert provider is not None
    assert provider["api_key_enc"] is None  # pre-v2.1 provider is born without a key
    assert bool(provider["api_key_enc"]) is False  # has_key False


# ── provider key: round-trip + secret ────────────────────────────────────


def test_provider_key_round_trip_and_secrecy(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path), auth=_AuthWithSecret())

    created = routes_providers.create_provider(
        ProviderPayload(
            name="z.ai",
            base_url="https://z.ai/api/v1",
            api_key_env="ZAI_KEY",
            api_key="sk-live-888",
        ),
        request,
    )
    assert created["has_key"] is True
    serialized = json.dumps(created)
    assert "sk-live-888" not in serialized  # plaintext NUNCA volta
    assert "api_key_enc" not in serialized  # ciphertext NUNCA volta
    row = store.get_provider(created["id"])
    assert row["api_key_enc"] != "sk-live-888"  # ciphertext at rest
    assert decrypt_secret(SECRET, str(row["api_key_enc"])) == "sk-live-888"

    listing = routes_providers.list_providers(request)
    assert listing[0]["has_key"] is True
    assert "sk-live-888" not in json.dumps(listing)

    patched = routes_providers.patch_provider(created["id"], ProviderPatch(name="z"), request)
    assert patched["has_key"] is True  # null/ausente NÃO altera

    patched = routes_providers.patch_provider(created["id"], ProviderPatch(api_key=""), request)
    assert patched["has_key"] is False  # explicit "" REMOVES
    assert store.get_provider(created["id"])["api_key_enc"] is None

    patched = routes_providers.patch_provider(
        created["id"], ProviderPatch(api_key="sk-new-999"), request
    )
    assert patched["has_key"] is True  # valor novo substitui
    assert "sk-new-999" not in json.dumps(patched)
    row = store.get_provider(created["id"])
    assert decrypt_secret(SECRET, str(row["api_key_enc"])) == "sk-new-999"

    without_key = routes_providers.create_provider(
        ProviderPayload(name="sem-key"), request
    )
    assert without_key["has_key"] is False


# ── auth resolution in the proxy ───────────────────────────────────────────────


async def test_proxy_uses_stored_decrypted_key_and_upstream_model(tmp_path: Path) -> None:
    """Full v2.1 flow: key encrypted on the provider (decrypted in memory),
    upstream_model sent to the upstream, LOGICAL NAME in usage."""
    upstream = _RecordingUpstream(expect_key="sk-stored-123")
    platform = _with_auth(
        _llm_platform(
            tmp_path / "a", models=[{"name": "GLM-Flash", "default": True}], upstream=upstream
        )
    )
    store = platform.store
    pid = _provider_with_key(store, key="sk-stored-123")
    _amend(platform, "GLM-Flash", pid, upstream_model="glm-5.3-flash", default=True)

    resp = await _chat_from(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert upstream.calls[0]["auth"] == "Bearer sk-stored-123"  # decifrada
    assert upstream.calls[0]["model"] == "glm-5.3-flash"  # upstream_model
    rec = platform.quota.reconciled[0]
    assert rec["model"] == "GLM-Flash"  # LOGICAL NAME in usage (stable tracking)


async def _chat_from(platform: SimpleNamespace, body: dict[str, Any]):
    from test_models_router import _LLMRequest, chat_completions

    return await chat_completions(_LLMRequest(platform, body))


async def test_proxy_falls_back_to_provider_env(tmp_path: Path) -> None:
    """Provider without a stored key, only api_key_env (legacy S1) — env used."""
    upstream = _RecordingUpstream(expect_key="up-stream-key")
    platform = _with_auth(
        _llm_platform(tmp_path / "b", models=[{"name": "m", "default": True}], upstream=upstream)
    )
    store = platform.store
    pid = _provider_with_key(store, api_key_env="PLATFORM_TEST_UPSTREAM_KEY")
    _amend(platform, "m", pid, default=True)

    resp = await _chat_from(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert upstream.calls[0]["auth"] == "Bearer up-stream-key"


async def test_provider_auth_wins_over_row_legacy_env(tmp_path: Path) -> None:
    """Provider with configured auth (env pointing to a nonexistent var)
    wins over the row: the row's legacy does NOT leak as Authorization."""
    upstream = _RecordingUpstream(expect_absent=True)
    platform = _with_auth(
        _llm_platform(tmp_path / "c", models=[{"name": "m", "default": True}], upstream=upstream)
    )
    store = platform.store
    pid = _provider_with_key(store, api_key_env="PLATFORM_TEST_UNSET_KEY")
    _amend(platform, "m", pid, default=True, row_env="PLATFORM_TEST_UPSTREAM_KEY")

    resp = await _chat_from(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert upstream.calls[0]["auth"] == ""  # no header — the provider sends


async def test_provider_without_key_sends_no_authorization(tmp_path: Path) -> None:
    """Local provider with no key at all — NO Authorization (before it went 'Bearer '
    empty); the legacy row's env is not consulted (provider wins)."""
    upstream = _RecordingUpstream(expect_absent=True)
    platform = _with_auth(
        _llm_platform(tmp_path / "d", models=[{"name": "llama", "default": True}], upstream=upstream)
    )
    store = platform.store
    pid = _provider_with_key(store, name="ollama", base_url="http://127.0.0.1:11434/v1", local=True)
    _amend(platform, "llama", pid, default=True, row_env="PLATFORM_TEST_UPSTREAM_KEY")

    resp = await _chat_from(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert upstream.calls[0]["auth"] == ""


async def test_corrupt_stored_key_degrades_to_no_auth(tmp_path: Path) -> None:
    """Unreadable ciphertext (rotated secret) ⇒ no Authorization — the
    upstream answers a visible 401; NEVER a cryptographic exception in the request."""
    upstream = _RecordingUpstream(expect_absent=True)
    platform = _with_auth(
        _llm_platform(tmp_path / "e", models=[{"name": "m", "default": True}], upstream=upstream)
    )
    store = platform.store
    pid = _provider_with_key(store, key="sk-qualquer")
    # encrypt with ANOTHER secret → decrypt fails in the request
    store.set_provider_api_key(pid, encrypt_secret("outro-secret", "sk-qualquer"))
    _amend(platform, "m", pid, default=True)

    resp = await _chat_from(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert upstream.calls[0]["auth"] == ""


async def test_fallback_model_uses_its_own_provider_key(tmp_path: Path) -> None:
    """Fallback to another provider ⇒ auth re-resolved PER ATTEMPT."""
    upstream = _ScriptedTwoStep()
    platform = _with_auth(
        _llm_platform(
            tmp_path / "f",
            models=[{"name": "primary", "default": True}, {"name": "backup"}],
            upstream=upstream,
        )
    )
    platform.store.set_router_config("primary", "backup", False, None)
    store = platform.store
    p1 = _provider_with_key(store, name="a", key="sk-primary")
    p2 = _provider_with_key(store, name="b", base_url="https://b.dev/v1", key="sk-backup")
    _amend(platform, "primary", p1, default=True)
    _amend(platform, "backup", p2)

    resp = await _chat_from(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert upstream.calls[0]["auth"] == "Bearer sk-primary"
    assert upstream.calls[1]["auth"] == "Bearer sk-primary"  # retry on the same model
    assert upstream.calls[2]["auth"] == "Bearer sk-backup"



async def test_usage_records_effective_upstream_and_provider(tmp_path: Path) -> None:
    """NAIE §0.1: usage stores the LOGICAL name in `model` and who actually served
    (upstream_model + provider_id) — on fallback, the fallback's."""
    upstream = _ScriptedTwoStep()
    platform = _with_auth(
        _llm_platform(
            tmp_path / "u",
            models=[{"name": "primary", "default": True}, {"name": "backup"}],
            upstream=upstream,
        )
    )
    store = platform.store
    store.set_router_config("primary", "backup", False, None)
    p1 = _provider_with_key(store, name="a", key="sk-primary")
    p2 = _provider_with_key(store, name="b", base_url="https://b.dev/v1", key="sk-backup")
    _amend(platform, "primary", p1, upstream_model="glm-5.3", default=True)
    _amend(platform, "backup", p2, upstream_model="gpt-x-2026")
    fake = platform.quota

    class _RecordingQuota:  # reconcile writes via the REAL insert_usage (reads the environment)
        check_and_reserve = fake.check_and_reserve
        release = fake.release

        def reconcile(self, user_id: str, est: float, actual: float, **kw: Any) -> None:
            store.insert_usage(
                user_id, "llm", kw["model"], kw["input_tokens"], kw["output_tokens"], actual
            )

    platform.quota = _RecordingQuota()

    resp = await _chat_from(platform, {"messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    row = store._conn.execute(
        "SELECT model, upstream_model, provider_id FROM usage_events"
    ).fetchone()
    assert dict(row) == {"model": "backup", "upstream_model": "gpt-x-2026", "provider_id": p2}
    # outside the proxy (embedding etc.) the environment is empty — nothing leaks between requests
    store.insert_usage("u1", "embedding", "emb", 1, 0, 0.0)
    last = store._conn.execute(
        "SELECT upstream_model, provider_id FROM usage_events ORDER BY id DESC"
    ).fetchone()
    assert dict(last) == {"upstream_model": "", "provider_id": ""}

class _ScriptedTwoStep:
    """500 on the first two calls (primary + retry on the same model), 200
    on the third (the fallback)."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.calls.append(
            {"model": body.get("model"), "auth": request.headers.get("authorization", "")}
        )
        if len(self.calls) <= 2:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json=UPSTREAM_OK)


# ── CRUD: a model without a provider no longer exists ────────────────────────────────


def test_patch_model_to_disabled_provider_is_422(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path), auth=_AuthWithSecret())
    p_ok = _provider_with_key(store, name="ok")
    p_off = _provider_with_key(store, name="off", enabled=False)
    routes_models.create_model(
        ModelPayload(name="m", provider_id=p_ok, upstream_model="up"), request
    )

    with pytest.raises(HTTPException) as exc:  # switch to a disabled provider
        routes_models.patch_model("m", ModelPatch(provider_id=p_off), request)
    assert exc.value.status_code == 422
    assert store.list_models()[0]["provider_id"] == p_ok  # nada mudou



def test_patch_model_keeping_disabled_provider_is_allowed(tmp_path: Path) -> None:
    """v2.1 review: resending the SAME provider_id (the dialog always sends it) does not
    revalidate the provider — otherwise a disabled provider blocks editing and
    even turning off the model itself (422)."""
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path), auth=_AuthWithSecret())
    pid = _provider_with_key(store, name="ok")
    routes_models.create_model(
        ModelPayload(name="m", provider_id=pid, upstream_model="up"), request
    )
    store.update_provider(pid, enabled=False)

    row = routes_models.patch_model(
        "m", ModelPatch(provider_id=pid, upstream_model="up-2", enabled=False), request
    )
    assert row["enabled"] in (0, False) and row["upstream_model"] == "up-2"
    row = routes_models.patch_model("m", ModelPatch(enabled=True), request)
    assert row["enabled"] in (1, True)


def test_create_provider_key_in_single_insert(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path), auth=_AuthWithSecret())
    calls: list[object] = []
    original = store.set_provider_api_key
    store.set_provider_api_key = lambda *a: calls.append(a) or original(*a)  # type: ignore[method-assign]

    created = routes_providers.create_provider(
        ProviderPayload(name="p", base_url="https://x.ai/v1/", api_key="sk-1"), request
    )
    assert created["has_key"] is True
    assert calls == []  # key came in the INSERT, no second write
    assert created["base_url"] == "https://x.ai/v1"  # trailing "/" normalized
    patched = routes_providers.patch_provider(
        created["id"], ProviderPatch(base_url="https://y.ai/v1/"), request
    )
    assert patched["base_url"] == "https://y.ai/v1"


def test_corrupt_stored_key_is_logged_without_secret(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from nexus_platform_server.llm_proxy import _provider_auth

    platform = SimpleNamespace(auth=_AuthWithSecret())
    provider = {"id": "prov-1", "api_key_enc": "not-a-fernet-token"}
    with caplog.at_level("WARNING", logger="nexus_platform_server.llm_proxy"):
        assert _provider_auth(platform, provider) is None
    assert "prov-1" in caplog.text
    assert "not-a-fernet-token" not in caplog.text

# ── boot migration: no model without a provider ─────────────────────────────


def _legacy_db(db_path: Path) -> None:
    """Schema BEFORE v2.1: models without provider_id (nor the column)."""
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE models(name TEXT PRIMARY KEY, base_url TEXT, api_key_env TEXT,"
        " upstream_model TEXT, input_price REAL, output_price REAL, is_default INTEGER,"
        " enabled INTEGER, updated_at TEXT)"
    )
    conn.execute(
        "INSERT INTO models VALUES('glm','https://z.ai/api/v1','ZAI_KEY','glm-5.3',1,1,1,1,'t')"
    )
    conn.execute(
        "INSERT INTO models VALUES('glm-mini','https://z.ai/api/v1','ZAI_KEY','glm-4',1,1,0,1,'t')"
    )
    conn.execute(
        "INSERT INTO models VALUES('gpt','https://api.openai.com/v1','OPENAI_KEY','gpt-x',1,1,0,1,'t')"
    )
    conn.commit()
    conn.close()


def test_boot_migration_derives_providers_once_per_group(tmp_path: Path) -> None:
    db = tmp_path / "platform.db"
    _legacy_db(db)
    store = PlatformStore(db)

    assert routes_models.derive_providers_from_legacy_models(store) == 3

    providers = {p["name"]: p for p in store.list_providers()}
    assert set(providers) == {"z.ai", "openai.com"}  # ONE per group (base_url+env)
    rows = {r["name"]: r for r in store.list_models()}
    assert rows["glm"]["provider_id"] == rows["glm-mini"]["provider_id"]
    assert rows["glm"]["provider_id"] != rows["gpt"]["provider_id"]
    zai = providers["z.ai"]
    assert zai["base_url"] == "https://z.ai/api/v1"
    assert zai["api_key_env"] == "ZAI_KEY"  # herdado
    assert zai["enabled"] == 1 and zai["local"] == 0

    # idempotent: running again is a no-op
    assert routes_models.derive_providers_from_legacy_models(store) == 0
    assert len(store.list_providers()) == 2

    # NEW legacy row with the same group REUSES the derived provider
    store.upsert_model(
        name="glm-novo", base_url="https://z.ai/api/v1", api_key_env="ZAI_KEY",
        upstream_model="glm-6", input_price=1, output_price=1,
        is_default=False, enabled=True,
    )
    assert routes_models.derive_providers_from_legacy_models(store) == 1
    assert len(store.list_providers()) == 2
    rows = {r["name"]: r for r in store.list_models()}
    assert rows["glm-novo"]["provider_id"] == rows["glm"]["provider_id"]



def test_boot_migration_never_reuses_disabled_provider(tmp_path: Path) -> None:
    """v2.1 review: reusing a DISABLED provider would leave the legacy model
    (which resolved before boot) unresolvable (404) — creates a new derived one."""
    store = PlatformStore(tmp_path / "platform.db")
    off = uuid.uuid4().hex
    store.create_provider(
        provider_id=off, name="z.ai", base_url="https://z.ai/api/v1",
        api_key_env="ZAI_KEY", local=False, enabled=False,
    )
    store.upsert_model(
        name="glm", base_url="https://z.ai/api/v1", api_key_env="ZAI_KEY",
        upstream_model="glm-5", input_price=1, output_price=1,
        is_default=False, enabled=True,
    )

    assert routes_models.derive_providers_from_legacy_models(store) == 1
    provider = store.get_provider(str(store.list_models()[0]["provider_id"]))
    assert provider is not None and provider["id"] != off
    assert provider["enabled"] == 1 and provider["name"] == "z.ai-2"
    assert routes_models.derive_providers_from_legacy_models(store) == 0

def test_boot_migration_name_collision_gets_suffix(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.create_provider(
        provider_id=uuid.uuid4().hex, name="box.com", base_url="http://outro/v1",
        api_key_env="OTHER", local=False, enabled=True,
    )
    store.upsert_model(
        name="m", base_url="https://api.box.com/v1", api_key_env="K", upstream_model="m",
        input_price=1, output_price=1, is_default=False, enabled=True,
    )

    routes_models.derive_providers_from_legacy_models(store)

    names = sorted(p["name"] for p in store.list_providers())
    assert names == ["box.com", "box.com-2"]  # derived host, collision → -2
    row = store.list_models()[0]
    provider = store.get_provider(str(row["provider_id"]))
    assert provider is not None and provider["name"] == "box.com-2"


def test_create_app_gives_seeded_models_providers(tmp_path: Path) -> None:
    """Full boot (create_app): the toml seed's glm now has a provider —
    it is what the UI will display."""
    from conftest import make_config

    from nexus_platform_server.app import create_app

    config = make_config(
        tmp_path, models=[{"name": "glm-flash", "base_url": "https://api.z.ai/api/paas/v4"}]
    )
    app = create_app(config)
    store = app.state.platform.store
    rows = {r["name"]: r for r in store.list_models()}
    assert rows["glm-flash"]["provider_id"]
    provider = store.get_provider(str(rows["glm-flash"]["provider_id"]))
    assert provider is not None
    assert provider["name"] == "z.ai"  # host, without the "api." prefix
    assert provider["base_url"] == "https://api.z.ai/api/paas/v4"
    assert provider["api_key_env"] == "PLATFORM_TEST_UPSTREAM_KEY"  # inherited from the seed


# ── logical name rename (PATCH with `name`) ─────────────────────────────────


def _model_named(store: PlatformStore, name: str, *, default: bool = False) -> None:
    store.upsert_model(
        name=name, base_url="http://x/v1", api_key_env="K", upstream_model=name,
        input_price=1, output_price=1, is_default=default, enabled=True,
    )


def test_rename_model_simple_and_combined_with_other_fields(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path), auth=_AuthWithSecret())
    pid = _provider_with_key(store)
    routes_models.create_model(
        ModelPayload(name="glm-flash", provider_id=pid, upstream_model="glm-5.3"), request
    )

    # renome + outros campos NO MESMO PATCH
    patched = routes_models.patch_model(
        "glm-flash",
        ModelPatch(name="glm", upstream_model="glm-5.3-flash", input_price=3.0),
        request,
    )
    assert patched["name"] == "glm"
    assert patched["upstream_model"] == "glm-5.3-flash"
    assert patched["input_price"] == pytest.approx(3.0)
    rows = [r["name"] for r in store.list_models()]
    assert rows == ["glm"]  # the old row does NOT remain (PK swap, not copy)
    patched = routes_models.patch_model("glm", ModelPatch(input_price=4.0), request)
    assert patched["name"] == "glm"  # the model now answers by the new name


def test_rename_cascades_to_strategies_router_and_group_gates(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path), auth=_AuthWithSecret())
    store.create_plan(
        "g1", "team", None, 25, 0, 20, "pool",
        json.dumps({"models": ["fast", "outro"], "outra_flag": "preserva"}, ensure_ascii=False),
    )
    store.create_plan("g2", "sem-gate", None, 25, 0, 20, "pool", "{}")
    _model_named(store, "fast", default=True)
    _model_named(store, "big")
    store.set_router_config("fast", "big", True, "big")  # fast in all THREE roles
    store.set_strategy("economy", "fast", "big")  # fast as primary AND another's fallback
    store.set_strategy("balanced", "big", None)
    store.set_strategy("performance", "big", "fast")  # fast ONLY as fallback
    store.insert_usage("u1", "llm", "fast", 10, 5, 0.01)  # PRE-rename history

    patched = routes_models.patch_model("fast", ModelPatch(name="turbo"), request)

    assert patched["name"] == "turbo"
    assert [r["name"] for r in store.list_models()] == ["big", "turbo"]
    cfg = store.get_router_config()
    assert cfg is not None
    assert (cfg["default_model"], cfg["fallback_model"], cfg["complex_model"]) == (
        "turbo", "big", "big",
    )
    assert store.get_strategy("economy")["model"] == "turbo"  # principal renomeado
    assert store.get_strategy("performance")["fallback"] == "turbo"  # fallback renomeado
    assert store.get_strategy("balanced")["model"] == "big"  # other's untouched
    # g1's gate: only the renamed one leaves; the rest of the JSON is preserved
    flags = json.loads(store.get_plan("g1")["flags_json"])
    assert flags["models"] == ["turbo", "outro"]
    assert flags["outra_flag"] == "preserva"
    # group WITHOUT a model gate is not touched
    assert store.get_plan("g2")["flags_json"] == "{}"
    # usage_events does NOT change — history stays under the old name
    rows = store.usage_by_model_strategy()["rows"]
    assert {"model": "fast", "strategy": "", "calls": 1} in [
        {k: r[k] for k in ("model", "strategy", "calls")} for r in rows
    ]


def test_rename_rejections_leave_catalog_untouched(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path), auth=_AuthWithSecret())
    _model_named(store, "m1", default=True)
    _model_named(store, "m2")

    with pytest.raises(HTTPException) as exc:  # name already exists → 409
        routes_models.patch_model("m1", ModelPatch(name="m2"), request)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:  # reserved by the router
        routes_models.patch_model("m1", ModelPatch(name="auto"), request)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:  # strategies namespace
        routes_models.patch_model("m1", ModelPatch(name="strategy:economy"), request)
    assert exc.value.status_code == 409

    # nothing changed in the catalog
    assert {r["name"] for r in store.list_models()} == {"m1", "m2"}
    assert [r for r in store.list_models() if r["name"] == "m1"][0]["is_default"] == 1


def test_patch_without_name_stays_partial(tmp_path: Path) -> None:
    """PATCH without `name` stays partial — never touches the name (contract that
    the v2.1 front already uses for price/prices/default)."""
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path), auth=_AuthWithSecret())
    _model_named(store, "m1")

    patched = routes_models.patch_model("m1", ModelPatch(input_price=9.0), request)

    assert patched["name"] == "m1"
    assert patched["input_price"] == pytest.approx(9.0)
    assert [r["name"] for r in store.list_models()] == ["m1"]


async def test_renamed_model_resolves_and_serves_by_new_name(tmp_path: Path) -> None:
    """End to end of the rename in the proxy: the NEW name resolves (the old one 404s) and the
    upstream keeps receiving the renamed record's upstream_model."""
    upstream = _RecordingUpstream(expect_key="sk-stored-123")
    platform = _with_auth(
        _llm_platform(tmp_path / "g", models=[{"name": "glm-flash", "default": True}], upstream=upstream)
    )
    store = platform.store
    pid = _provider_with_key(store, key="sk-stored-123")
    _amend(platform, "glm-flash", pid, upstream_model="glm-5.3-flash", default=True)
    assert store.rename_model("glm-flash", "glm")

    assert resolve_model(platform, "glm") is not None
    assert resolve_model(platform, "glm-flash") is None  # the old one no longer resolves
    resp = await _chat_from(platform, {"model": "glm", "messages": [{"role": "user", "content": "oi"}]})

    assert resp.status_code == 200
    assert upstream.calls[0]["model"] == "glm-5.3-flash"  # upstream_model intacto
    assert platform.quota.reconciled[0]["model"] == "glm"  # usage no NOVO nome


# ── provider model probe ─────────────────────────────────────────────


async def test_probe_returns_sorted_ids_with_stored_key(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    upstream = _ProbeUpstream(
        body={"data": [{"id": "glm-4"}, {"id": "glm-5.3-flash"}, {"id": "glm-4"}]},
        expect_key="sk-stored-123",
    )
    request = _probe_request(store, tmp_path, upstream)
    pid = _provider_with_key(store, key="sk-stored-123")

    resp = await routes_providers.probe_models(pid, request)

    assert resp.status_code == 200
    assert json.loads(resp.body) == {"models": ["glm-4", "glm-5.3-flash"]}  # sorted, no dups
    assert "sk-stored-123" not in resp.body.decode()


async def test_probe_uses_env_when_no_stored_key(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    upstream = _ProbeUpstream(expect_key="up-stream-key")
    request = _probe_request(store, tmp_path, upstream)
    pid = _provider_with_key(store, api_key_env="PLATFORM_TEST_UPSTREAM_KEY")

    resp = await routes_providers.probe_models(pid, request)

    assert resp.status_code == 200


async def test_probe_401_maps_to_upstream_error_message(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    upstream = _ProbeUpstream(status=401, body={"error": "bad key"})
    request = _probe_request(store, tmp_path, upstream)
    pid = _provider_with_key(store, key="sk-live-888")

    resp = await routes_providers.probe_models(pid, request)

    assert resp.status_code == 503  # 502 would be masked by an edge proxy
    data = json.loads(resp.body)
    assert data["error"]["code"] == "upstream_error"
    assert data["error"]["message"] == "invalid key or insufficient permission"
    assert data["error"]["upstream_status"] == 401
    # the key NEVER appears in the error
    assert "sk-live-888" not in resp.body.decode()


async def test_probe_403_same_message(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    upstream = _ProbeUpstream(status=403, body={"error": "forbidden"})
    request = _probe_request(store, tmp_path, upstream)
    pid = _provider_with_key(store)

    resp = await routes_providers.probe_models(pid, request)

    assert resp.status_code == 503  # 502 would be masked by an edge proxy
    data = json.loads(resp.body)
    assert data["error"]["message"] == "invalid key or insufficient permission"


async def test_probe_network_failure_is_provider_unreachable(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    upstream = _ProbeUpstream(fail=True)
    request = _probe_request(store, tmp_path, upstream)
    pid = _provider_with_key(store)

    resp = await routes_providers.probe_models(pid, request)

    assert resp.status_code == 503  # 502 would be masked by an edge proxy
    assert json.loads(resp.body)["error"]["code"] == "provider_unreachable"


async def test_probe_without_upstream_client_is_hermetic_503(tmp_path: Path) -> None:
    """Without a shared client (standalone route): own client — connection to a
    closed port on loopback becomes provider_unreachable (no real network)."""
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store, _config(tmp_path), auth=_AuthWithSecret())
    pid = _provider_with_key(store, base_url="http://127.0.0.1:1/v1")

    resp = await routes_providers.probe_models(pid, request)

    assert resp.status_code == 503  # 502 would be masked by an edge proxy
    assert json.loads(resp.body)["error"]["code"] == "provider_unreachable"


async def test_probe_provider_without_base_url_is_422(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _probe_request(store, tmp_path, _ProbeUpstream())
    pid = _provider_with_key(store, base_url="")

    with pytest.raises(HTTPException) as exc:
        await routes_providers.probe_models(pid, request)
    assert exc.value.status_code == 422


async def test_probe_unknown_provider_is_404(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _probe_request(store, tmp_path, _ProbeUpstream())

    with pytest.raises(HTTPException) as exc:
        await routes_providers.probe_models("ghost", request)
    assert exc.value.status_code == 404


async def test_probe_provider_without_key_sends_no_auth(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    upstream = _ProbeUpstream(expect_absent=True)
    request = _probe_request(store, tmp_path, upstream)
    pid = _provider_with_key(store, name="ollama", base_url="http://127.0.0.1:11434/v1", local=True)

    resp = await routes_providers.probe_models(pid, request)

    assert resp.status_code == 200
