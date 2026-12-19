# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Model catalog (OpenRouter) for /admin/models/suggest — no real network."""

from __future__ import annotations

import datetime as dt
import json
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from conftest import make_config
from nexus_platform_server import model_catalog as mc
from nexus_platform_server import routes_models
from nexus_platform_server.app import create_app
from nexus_platform_server.auth import Principal
from nexus_platform_server.config import PlatformConfig


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    mc.reset_memory()

    def boom() -> None:  # any test that forgets to inject the network fails
        raise AssertionError("rede real")

    monkeypatch.setattr(mc, "_transport_factory", boom)


def _raw(mid: str, name: str | None = None, **kw: Any) -> dict[str, Any]:
    return {"id": mid, "name": name or mid, **kw}


CATALOG = {
    "data": [
        _raw(
            "z-ai/glm-5.4-20261202", "Z.ai: GLM 5.4",
            context_length=200000,
            architecture={"input_modalities": ["text", "image"]},
            pricing={"prompt": "0.0000006", "completion": "0.0000022", "input_cache_read": "0"},
            supported_parameters=["tools", "reasoning"],
            is_open_weight=True,
        ),
        _raw("openai/gpt-4o", "OpenAI: GPT-4o", pricing={"prompt": "0.0000025", "completion": "0.00001"}),
        _raw("openai/gpt-4o-mini", "OpenAI: GPT-4o mini"),
        _raw("meta/llama-3-70b", "Meta: Llama 3 70B"),
    ]
}


def _transport(body: Any = None, *, status: int = 200, ctype: str = "application/json",
               raw: bytes | None = None, calls: list | None = None) -> Any:
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(req)
        content = raw if raw is not None else json.dumps(body).encode()
        return httpx.Response(status, content=content, headers={"content-type": ctype})

    return lambda: httpx.MockTransport(handler)


# --- parsing ------------------------------------------------------------------


def test_parse_entry_fields() -> None:
    e = mc.parse_entry(CATALOG["data"][0])
    assert e == {
        "id": "z-ai/glm-5.4-20261202", "name": "Z.ai: GLM 5.4", "context_window": 200000,
        "input_price": 0.6, "output_price": 2.2, "cached_input_price": 0,
        "vision": True, "reasoning_levels": ["low", "medium", "high"], "open_weight": True,
    }
    assert e["cached_input_price"] == 0 and e["cached_input_price"] is not None


def test_price_null_vs_zero() -> None:
    p = mc._price
    assert p("0") == 0 and p("0") is not None
    assert p(None) is None and p("-1") is None and p("abc") is None
    assert p("nan") is None and p("inf") is None and p(True) is None and p([]) is None
    assert p("0.00000123456789") == 1.234568  # 6 decimal places


def test_parse_defaults_and_hints() -> None:
    e = mc.parse_entry(_raw("a/b", supported_parameters=["include_reasoning"]))
    assert e["reasoning_levels"] == ["low", "medium", "high"]
    assert e["vision"] is False and e["open_weight"] is None
    assert e["input_price"] is None and e["context_window"] is None
    assert mc.parse_entry(_raw("a/b", is_open_weight="yes"))["open_weight"] is None
    assert mc.parse_entry({"id": "x"})["name"] == "x"


def test_malformed_entries_skipped() -> None:
    out = mc.parse_catalog({"data": [None, 3, {"name": "no id"}, {"id": ""}, {"id": 7}, _raw("ok/m")]})
    assert [e["id"] for e in out] == ["ok/m"]
    for bad in ([], {"data": "x"}, {}, None):
        with pytest.raises(mc.CatalogError):
            mc.parse_catalog(bad)


# --- normalization and matching ---------------------------------------------------


def test_tokens_normalisation() -> None:
    assert mc.tokens("z-ai/glm-5.4-20261202") == ["glm", "5", "4"]
    assert mc.tokens("vendor/Model_X-2025-01-01") == ["model", "x"]
    assert mc.tokens("GPT 4o") == mc.tokens("openai/gpt-4o") == ["gpt", "4o"]
    assert mc.tokens("Z.ai: GLM 5.4", is_name=True) == ["glm", "5", "4"]


def _ids(q: str, limit: int = 5) -> list[str]:
    entries = mc.parse_catalog(CATALOG)
    return [m["id"] for m in mc.match(entries, q, limit)]


def test_match_cases() -> None:
    assert _ids("glm-5.4")[0] == "z-ai/glm-5.4-20261202"
    assert mc.match(mc.parse_catalog(CATALOG), "glm-5.4", 5)[0]["score"] == 1.0
    assert _ids("GPT 4o")[0] == "openai/gpt-4o"
    assert _ids("openai/gpt-4o")[0] == "openai/gpt-4o"
    assert _ids("glm-5.4-2026-12-02")[0] == "z-ai/glm-5.4-20261202"


def test_match_ordering_and_threshold() -> None:
    res = mc.match(mc.parse_catalog(CATALOG), "gpt-4o", 5)
    assert [m["id"] for m in res] == ["openai/gpt-4o", "openai/gpt-4o-mini"]  # exact > prefix
    assert res[0]["score"] > res[1]["score"] >= mc.MIN_SCORE
    assert _ids("totally unrelated words") == []
    assert _ids("gpt claude") == []  # Jaccard 1/3 < 0.35 against "gpt 4o": drops out
    assert all(m["source"] == "openrouter" for m in res)


def test_match_tie_sorted_by_name_and_limit_clamp() -> None:
    entries = mc.parse_catalog({"data": [_raw(f"v/m-{c}", f"Name {c}") for c in "dcba"]})
    got = [m["name"] for m in mc.match(entries, "m", 10)]
    assert got == sorted(got)
    assert len(mc.match(entries, "m", 0)) == 1
    many = mc.parse_catalog({"data": [_raw(f"v/m-{i}") for i in range(30)]})
    assert len(mc.match(many, "m", 99)) == 10


# --- rede ---------------------------------------------------------------------------


async def test_fetch_ok_plain_get(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[httpx.Request] = []
    monkeypatch.setattr(mc, "_transport_factory", _transport(CATALOG, calls=calls))
    entries = await mc.fetch_catalog()
    assert len(entries) == 4
    (req,) = calls
    assert req.method == "GET" and str(req.url) == mc.CATALOG_URL and not req.content
    assert not {"authorization", "cookie"} & set(req.headers)


@pytest.mark.parametrize(
    "kw",
    [
        {"status": 500, "body": {}},
        {"status": 302, "body": {}},
        {"ctype": "text/html", "body": CATALOG},
        {"raw": b"not json at all"},
        {"body": {"data": "nope"}},
    ],
)
async def test_fetch_upstream_errors(monkeypatch: pytest.MonkeyPatch, kw: dict[str, Any]) -> None:
    monkeypatch.setattr(mc, "_transport_factory", _transport(**kw))
    with pytest.raises(mc.CatalogError) as e:
        await mc.fetch_catalog()
    assert e.value.kind == "upstream_error"


async def test_fetch_size_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    big = b'{"data":[],"pad":"' + b"x" * (mc.MAX_BODY_BYTES + 10) + b'"}'
    monkeypatch.setattr(mc, "_transport_factory", _transport(raw=big))
    with pytest.raises(mc.CatalogError) as e:
        await mc.fetch_catalog()
    assert e.value.kind == "upstream_error"


async def test_fetch_transport_error_is_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(mc, "_transport_factory", lambda: httpx.MockTransport(handler))
    with pytest.raises(mc.CatalogError) as e:
        await mc.fetch_catalog()
    assert e.value.kind == "offline"


# --- cache --------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.t = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)

    def __call__(self) -> dt.datetime:
        return self.t


def _counting_fetch(monkeypatch: pytest.MonkeyPatch, result: Any) -> list[int]:
    n: list[int] = []

    async def fake() -> list[dict[str, Any]]:
        n.append(1)
        if isinstance(result, mc.CatalogError):
            raise result
        return result

    monkeypatch.setattr(mc, "fetch_catalog", fake)
    return n


async def test_cache_ttl_and_refetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(mc, "_now", clock)
    n = _counting_fetch(monkeypatch, mc.parse_catalog(CATALOG))
    r1 = await mc.suggest(tmp_path, "gpt-4o")
    assert (r1["error"], r1["stale"], len(n)) == (None, False, 1)
    assert r1["fetched_at"] == clock.t.isoformat() and r1["matches"]
    clock.t += dt.timedelta(hours=5, minutes=59)
    await mc.suggest(tmp_path, "glm")
    assert len(n) == 1  # within the TTL: no network
    clock.t += dt.timedelta(minutes=2)
    await mc.suggest(tmp_path, "glm")
    assert len(n) == 2  # TTL expired


async def test_disk_copy_survives_restart_and_serves_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(mc, "_now", clock)
    _counting_fetch(monkeypatch, mc.parse_catalog(CATALOG))
    await mc.suggest(tmp_path, "gpt")
    mc.reset_memory()  # "restart"
    n = _counting_fetch(monkeypatch, mc.CatalogError("offline"))
    fresh = await mc.suggest(tmp_path, "gpt-4o")  # disk within the TTL
    assert (fresh["error"], fresh["stale"], len(n)) == (None, False, 0)
    clock.t += dt.timedelta(hours=7)
    mc.reset_memory()
    old = await mc.suggest(tmp_path, "gpt-4o")
    assert (old["error"], old["stale"], len(n)) == ("offline", True, 1)
    assert old["matches"][0]["id"] == "openai/gpt-4o"
    _counting_fetch(monkeypatch, mc.CatalogError("upstream_error"))
    mc.reset_memory()
    assert (await mc.suggest(tmp_path, "gpt-4o"))["error"] == "upstream_error"


async def test_no_cache_and_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _counting_fetch(monkeypatch, mc.CatalogError("offline"))
    r = await mc.suggest(tmp_path, "gpt")
    assert r == {"matches": [], "fetched_at": None, "stale": False, "error": "offline"}


async def test_corrupt_disk_copy_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = tmp_path / "catalog"
    d.mkdir()
    (d / "openrouter.json").write_text("{garbage")
    _counting_fetch(monkeypatch, mc.CatalogError("offline"))
    assert (await mc.suggest(tmp_path, "gpt"))["matches"] == []


async def test_disabled_makes_no_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    n = _counting_fetch(monkeypatch, [])
    r = await mc.suggest(tmp_path, "gpt", enabled=False)
    assert r == {"matches": [], "fetched_at": None, "stale": False, "error": "disabled"}
    assert n == [] and not (tmp_path / "catalog").exists()


async def test_disk_permissions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _counting_fetch(monkeypatch, mc.parse_catalog(CATALOG))
    await mc.suggest(tmp_path, "gpt")
    d = tmp_path / "catalog"
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE((d / "openrouter.json").stat().st_mode) == 0o600
    assert [p.name for p in d.iterdir()] == ["openrouter.json"]  # no leftover tmp


# --- config -------------------------------------------------------------------------


def _load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, toml: str) -> PlatformConfig:
    (tmp_path / "platform.toml").write_text(toml)
    monkeypatch.setenv("NEXUS_PLATFORM_HOME", str(tmp_path))
    return PlatformConfig.load()


def test_config_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = _load(tmp_path, monkeypatch, "")
    assert (c.catalog_enabled, c.catalog_ttl_hours) == (True, 6)
    c = _load(tmp_path, monkeypatch, "[catalog]\nenabled = false\nttl_hours = 12\n")
    assert (c.catalog_enabled, c.catalog_ttl_hours) == (False, 12)
    c = _load(tmp_path, monkeypatch, '[catalog]\nenabled = "no"\nttl_hours = -3\n')
    assert (c.catalog_enabled, c.catalog_ttl_hours) == (True, 6)
    c = _load(tmp_path, monkeypatch, '[catalog]\nttl_hours = "x"\n')
    assert c.catalog_ttl_hours == 6
    c = _load(tmp_path, monkeypatch, "catalog = 3\n")
    assert (c.catalog_enabled, c.catalog_ttl_hours) == (True, 6)


# --- rota ---------------------------------------------------------------------------


def _req(tmp_path: Path, role: str | None = "master", **cfg: Any) -> Any:
    config = SimpleNamespace(data_dir=tmp_path, **cfg)
    auth = SimpleNamespace(
        principal_from_bearer=lambda _r: Principal(user_id="m1", role=role) if role else None
    )
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        platform=SimpleNamespace(config=config, auth=auth))))


async def test_route_auth_and_blank_q(tmp_path: Path) -> None:
    with pytest.raises(HTTPException) as e:
        await routes_models.suggest_models(_req(tmp_path, None), q="gpt")
    assert e.value.status_code == 401
    with pytest.raises(HTTPException) as e:
        await routes_models.suggest_models(_req(tmp_path, "user"), q="gpt")
    assert e.value.status_code == 403
    for blank in ("", "   "):
        with pytest.raises(HTTPException) as e:
            await routes_models.suggest_models(_req(tmp_path), q=blank)
        assert e.value.status_code == 422


async def test_route_ok_limit_and_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _counting_fetch(monkeypatch, mc.parse_catalog(CATALOG))
    out = await routes_models.suggest_models(_req(tmp_path), q="gpt-4o", limit=1)
    assert [m["id"] for m in out["matches"]] == ["openai/gpt-4o"]
    out = await routes_models.suggest_models(_req(tmp_path), q="gpt-4o", limit=-5)
    assert len(out["matches"]) == 1
    out = await routes_models.suggest_models(_req(tmp_path, catalog_enabled=False), q="gpt")
    assert out["error"] == "disabled"


def test_route_declared_before_name_routes_and_via_http(tmp_path: Path) -> None:
    app = create_app(make_config(tmp_path / "p"))
    # the new FastAPI doesn't flatten included routers: checks the order in the router
    paths = [getattr(r, "path", "") for r in routes_models.admin_router.routes]
    suggest = paths.index("/admin/models/suggest")
    assert all(i > suggest for i, p in enumerate(paths) if p == "/admin/models/{name}")
    from fastapi.testclient import TestClient

    c = TestClient(app)  # no lifespan
    assert c.get("/admin/models/suggest", params={"q": "x"}).status_code == 401
    assert c.get("/admin/models/suggest").status_code == 422
