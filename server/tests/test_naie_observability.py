# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""NAIE phase 4 (gateway): `routing_decisions` audit trail, X-Nexus-Model headers,
shadow mode and /admin/routing endpoints.

Hermetic, like test_naie_reliability: real store in tmp_path and upstream
MockTransport (reuses the helpers from there)."""

from __future__ import annotations

import datetime as dt
import json
import logging
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from nexus_platform_server import routes_routing
from nexus_platform_server.auth import Principal
from nexus_platform_server.config import PlatformConfig
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.llm_proxy import (
    MODEL_HEADER,
    UPSTREAM_MODEL_HEADER,
    chat_completions,
)
from test_models_router import _LLMRequest
from test_naie_reliability import COMPLEX, SIMPLE, _call, _set, _tiered, _Up


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")


def _rows(p: SimpleNamespace, **kw: Any) -> list[dict[str, Any]]:
    return list(reversed(p.store.list_routing_decisions(limit=200, **kw)))  # oldest first


def _iso(days_ago: float) -> str:
    return (dt.datetime.now(dt.UTC) - dt.timedelta(days=days_ago)).isoformat()


# ── recording in the proxy ──────────────────────────────────────────────────────


async def test_ok_row_fields_and_headers(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    _set(p.store, "cheap", upstream_model="cheap-up")
    r = await _call(p, SIMPLE)
    assert r.headers[MODEL_HEADER] == "cheap"
    assert r.headers[UPSTREAM_MODEL_HEADER] == "cheap-up"
    (row,) = _rows(p)
    assert (row["user_id"], row["session_id"], row["requested"]) == ("u1", "s1", "auto")
    assert (row["route_source"], row["policy"], row["tier"]) == ("classified", "economy", "simple")
    assert (row["model"], row["upstream_model"]) == ("cheap", "cheap-up")
    assert (row["attempts"], row["fallback_used"], row["status"], row["http_status"]) == (1, 0, "ok", 200)
    assert row["cost_estimate_usd"] > 0
    # 10 in + 20 out a US$1/Mtok — the same value the reconcile received
    assert row["cost_actual_usd"] == pytest.approx(30 / 1e6)
    assert row["cost_actual_usd"] == pytest.approx(p.quota.reconciled[0]["actual"])
    assert row["latency_ms"] >= 0 and row["ts"]
    assert row["shadow_model"] is None and row["shadow_policy"] is None
    assert row["reasoning_effective"] != ""


async def test_candidates_ranked_and_discarded_are_capped(tmp_path: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    for i in range(18):  # 6 more eligible (ranked > 5) and 12 outside routing
        p.store.upsert_model(
            name=f"x{i}", base_url="http://127.0.0.1:1/v1", api_key_env="K",
            upstream_model=f"x{i}", input_price=2.0, output_price=2.0,
            is_default=False, enabled=True,
        )
        if i >= 6:
            _set(p.store, f"x{i}", routing_enabled=0)
    await _call(p, SIMPLE)
    cand = json.loads(_rows(p)[0]["candidates_json"])
    assert cand["ranked"][0]["model"] == _rows(p)[0]["model"]  # the winner leads
    assert len(cand["ranked"]) == 5 and len(cand["discarded"]) == 10
    assert all(d["reason"] == "routing_disabled" for d in cand["discarded"])
    assert {"quality", "cost"} <= set(cand["ranked"][0]["components"])
    assert len(_rows(p)[0]["candidates_json"]) <= 4000


async def test_pinned_and_explicit_have_no_candidates(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    await _call(p, SIMPLE, model="smart")
    p.store.set_strategy("economy", "mid", None)
    await _call(p, SIMPLE, model="strategy:economy")
    explicit, pinned = _rows(p)
    assert (explicit["route_source"], explicit["requested"], explicit["candidates_json"]) == (
        "explicit", "smart", None)
    assert (pinned["route_source"], pinned["policy"], pinned["candidates_json"]) == (
        "pinned", "economy", None)
    assert pinned["model"] == "mid"


async def test_fallback_row(tmp_path: Path) -> None:
    up = _Up(dead=("smart",))
    p = _tiered(tmp_path, up)
    r = await _call(p, COMPLEX)  # smart, smart (retry), mid (fallback)
    assert r.status_code == 200 and r.headers[MODEL_HEADER] == "mid"
    (row,) = _rows(p)
    assert (row["model"], row["attempts"], row["fallback_used"]) == ("mid", 3, 1)
    assert row["fallback_model"] == "mid" and row["status"] == "ok"


async def test_error_row(tmp_path: Path) -> None:
    up = _Up(dead=("cheap", "mid", "smart"))
    p = _tiered(tmp_path, up)
    r = await _call(p, SIMPLE)
    assert r.status_code == 500
    (row,) = _rows(p)
    assert (row["status"], row["http_status"], row["attempts"]) == ("error", 500, 4)
    assert row["cost_actual_usd"] is None and row["cost_estimate_usd"] > 0


async def test_transport_error_row(tmp_path: Path) -> None:
    up = _Up(dead=("cheap", "mid", "smart"), status=0)
    p = _tiered(tmp_path, up)
    r = await _call(p, SIMPLE)
    assert r.status_code == 502
    (row,) = _rows(p)
    assert (row["status"], row["http_status"]) == ("error", 502)


async def test_client_error_4xx_row_is_error_without_retry(tmp_path: Path) -> None:
    up = _Up(dead=("cheap",), status=400)
    p = _tiered(tmp_path, up)
    await _call(p, SIMPLE)
    (row,) = _rows(p)
    assert (row["status"], row["http_status"], row["attempts"]) == ("error", 400, 1)


async def test_streaming_row_written_after_stream_ends(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    req = _LLMRequest(p, {"model": "auto", "messages": SIMPLE, "stream": True})
    resp = await chat_completions(req)
    assert resp.headers[MODEL_HEADER] == "cheap" and resp.headers[UPSTREAM_MODEL_HEADER] == "cheap"
    assert _rows(p) == []  # not finished yet
    async for _ in resp.body_iterator:
        pass
    (row,) = _rows(p)
    assert (row["status"], row["http_status"], row["model"]) == ("ok", 200, "cheap")
    assert row["cost_actual_usd"] == pytest.approx(2 / 1e6)  # usage 1+1 from the upstream


async def test_streaming_client_abort_row(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    req = _LLMRequest(p, {"model": "auto", "messages": SIMPLE, "stream": True})
    resp = await chat_completions(req)
    it = resp.body_iterator
    await it.__anext__()  # one chunk and the client disappears
    await it.aclose()
    (row,) = _rows(p)
    assert row["status"] == "client_abort" and row["cost_actual_usd"] is None
    assert p.quota.released  # the reservation was released as before


async def test_no_message_content_or_secrets_stored(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    secret = "SEKRET-USER-CONTENT-42"
    await _call(p, [{"role": "user", "content": f"analise ```{secret}```"}])
    dump = json.dumps(_rows(p), default=str)
    assert secret not in dump and "up-stream-key" not in dump


async def test_recording_failure_does_not_fail_request(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    p = _tiered(tmp_path, _Up())

    def boom(**_: Any) -> int:
        raise sqlite3.OperationalError("disk full")

    p.store.insert_routing_decision = boom  # type: ignore[method-assign]
    with caplog.at_level(logging.WARNING):
        r = await _call(p, SIMPLE)
        s = await _call(p, SIMPLE, stream=True)
    assert r.status_code == 200 and s.status_code == 200
    assert "routing decision write failed" in caplog.text
    assert len(p.quota.reconciled) == 2  # the settle was not affected


# ── store: migration, retention, update ──────────────────────────────────────


def test_table_migration_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "platform.db"
    PlatformStore(db)
    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE routing_decisions")  # database from before phase 4
    conn.commit()
    conn.close()
    store = PlatformStore(db)
    PlatformStore(db)  # no-op
    assert store.insert_routing_decision(user_id="u", model="m") == 1
    idx = {r[1] for r in sqlite3.connect(db).execute("PRAGMA index_list(routing_decisions)")}
    assert {"ix_routing_decisions_ts", "ix_routing_decisions_user_ts",
            "ix_routing_decisions_session"} <= idx


def test_retention_prunes_old_rows_at_most_hourly(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.insert_routing_decision(model="old", ts=_iso(40))
    store.insert_routing_decision(model="recent", ts=_iso(5))  # 1st write already pruned
    assert [r["model"] for r in store.list_routing_decisions()] == ["recent"]
    # within the same hour it does not prune again
    store.insert_routing_decision(model="old2", ts=_iso(40))
    store.insert_routing_decision(model="new")
    assert {r["model"] for r in store.list_routing_decisions()} == {"recent", "old2", "new"}
    store._routing_pruned_at = float("-inf")  # "one hour later" (independent of host uptime)
    store.insert_routing_decision(model="new2")
    assert {r["model"] for r in store.list_routing_decisions()} == {"recent", "new", "new2"}


def test_insert_unknown_column_and_update_outcome(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    with pytest.raises(TypeError):
        store.insert_routing_decision(content="nope")
    rid = store.insert_routing_decision(model="m", status="ok")
    assert store.update_routing_decision_outcome(
        rid, status="error", http_status=502, cost_actual_usd=0.5, latency_ms=12
    )
    row = store.list_routing_decisions()[0]
    assert (row["status"], row["http_status"], row["cost_actual_usd"]) == ("error", 502, 0.5)
    with pytest.raises(TypeError):
        store.update_routing_decision_outcome(rid, user_id="x")  # not an outcome
    assert store.update_routing_decision_outcome(9999, status="ok") is False


# ── shadow mode ──────────────────────────────────────────────────────────────


def _shadow(tmp_path: Path, up: _Up, on: bool = True) -> SimpleNamespace:
    p = _tiered(tmp_path, up)
    p.config.shadow = on
    return p


def test_config_shadow_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_PLATFORM_HOME", str(tmp_path))
    assert PlatformConfig.load().shadow is False
    (tmp_path / "platform.toml").write_text("[routing]\nshadow = true\n", encoding="utf-8")
    assert PlatformConfig.load().shadow is True
    (tmp_path / "platform.toml").write_text('[routing]\nshadow = "yes"\n', encoding="utf-8")
    assert PlatformConfig.load().shadow is False  # only a real boolean turns it on


async def test_shadow_never_changes_served_model_or_upstream_body(tmp_path: Path) -> None:
    from test_models_router import RouterPayload

    # LEGACY baseline: router_config with default smart (policies out of the picture)
    base_up = _Up()
    base = _tiered(
        tmp_path / "base", base_up,
        router=RouterPayload(default_model="smart", fallback_model=None,
                             complex_enabled=False, complex_model=None),
    )
    await _call(base, SIMPLE)
    # shadow: no router_config, catalog default = smart; policy would say cheap
    sh_up = _Up()
    sh = _shadow(tmp_path / "sh", sh_up)
    r = await _call(sh, SIMPLE)
    assert sh_up.bodies == base_up.bodies  # body to the upstream identical
    assert sh_up.models == ["smart"]
    assert r.headers[MODEL_HEADER] == "smart" and r.headers["X-Nexus-Route-Source"] == "classified"
    (row,) = _rows(sh)
    assert (row["model"], row["shadow_model"], row["shadow_policy"]) == ("smart", "cheap", "economy")
    assert row["candidates_json"]  # the policy ranking stays in the audit
    # without shadow the same config serves the policy's choice
    off_up = _Up()
    off = _shadow(tmp_path / "off", off_up, on=False)
    await _call(off, SIMPLE)
    assert off_up.models == ["cheap"] and _rows(off)[0]["shadow_model"] is None


async def test_shadow_leaves_affinity_and_escalation_untouched(tmp_path: Path) -> None:
    up = _Up(dead=("smart",))
    p = _shadow(tmp_path, up)
    r = await _call(p, SIMPLE)  # legacy = smart (dead): retry + fallback; no escalation
    assert up.models[:2] == ["smart", "smart"] and r.status_code in (200, 500)
    state = p.store.get_session_routing("u1", "s1", "auto")
    assert state["selected_model"] == "smart"  # the affinity keeps what SERVED
    assert "cheap" not in up.models[:2]
    # shadow does not become the session model: the 2nd turn reuses the stored one
    r2 = await _call(p, SIMPLE)
    assert r2.headers["X-Nexus-Route-Source"] == "affinity"
    last = _rows(p)[-1]
    assert last["model"] != "cheap" and last["shadow_model"] == "cheap"


async def test_shadow_unpinned_strategy_and_local_fail_closed(tmp_path: Path) -> None:
    up = _Up()
    p = _shadow(tmp_path, up)
    r = await _call(p, SIMPLE, model="strategy:economy", session=None)
    assert r.status_code == 200 and up.models == ["smart"]  # legacy: catalog default
    row = _rows(p)[0]
    assert (row["strategy"], row["shadow_model"], row["shadow_policy"]) == ("economy", "cheap", "economy")
    # local stays fail-closed: no local model ⇒ 503, never serves cloud
    r = await _call(p, SIMPLE, model="strategy:local", session=None)
    assert r.status_code == 503 and up.models == ["smart"]


async def test_shadow_without_legacy_model_keeps_policy(tmp_path: Path) -> None:
    up = _Up()
    p = _shadow(tmp_path, up)
    p.store._conn.execute("UPDATE models SET is_default = 0")  # no default or router
    p.store._conn.commit()
    r = await _call(p, SIMPLE)
    assert r.status_code == 200 and up.models == ["cheap"]  # nothing to compare
    assert _rows(p)[0]["shadow_model"] is None


async def test_shadow_counts_agree_and_disagree(tmp_path: Path) -> None:
    p = _shadow(tmp_path, _Up())
    await _call(p, SIMPLE, session=None)  # legacy smart × policy cheap ⇒ disagrees
    await _call(p, COMPLEX, session=None)  # legacy smart × policy smart ⇒ agrees
    await _call(p, SIMPLE, session=None, model="mid")  # explicit: outside the shadow
    s = p.store.routing_summary(7)
    assert s["shadow"] == {"compared": 2, "agree": 1, "disagree": 1}
    assert s["total"] == 3


# ── /admin/routing endpoints ───────────────────────────────────────────────


def _areq(p: SimpleNamespace, role: str | None = "master") -> SimpleNamespace:
    p.auth = SimpleNamespace(
        principal_from_bearer=lambda _r: Principal(user_id="m1", role=role) if role else None
    )
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(platform=p)))


def _seed(p: SimpleNamespace) -> None:
    s = p.store
    s.insert_routing_decision(user_id="u1", session_id="a", model="cheap", route_source="classified",
                              policy="economy", attempts=1, cost_estimate_usd=0.1,
                              cost_actual_usd=0.08, status="ok", http_status=200,
                              candidates_json='{"ranked":[{"model":"cheap"}],"discarded":[]}',
                              shadow_model="cheap", shadow_policy="economy")
    s.insert_routing_decision(user_id="u1", session_id="a", model="mid", route_source="affinity",
                              policy="economy", attempts=3, fallback_used=1, cost_estimate_usd=0.3,
                              cost_actual_usd=0.2, status="ok", http_status=200,
                              shadow_model="smart", shadow_policy="performance")
    s.insert_routing_decision(user_id="u2", session_id="b", model="smart", route_source="explicit",
                              attempts=4, cost_estimate_usd=0.5, status="error", http_status=500)
    s.insert_routing_decision(user_id="u1", model="cheap", route_source="pinned", policy="balanced",
                              attempts=2, cost_estimate_usd=0.1, cost_actual_usd=0.1,
                              status="client_abort", http_status=200, ts=_iso(20))


@pytest.mark.parametrize("handler,kw", [
    (routes_routing.routing_status, {}),
    (routes_routing.routing_decisions, {}),
    (routes_routing.routing_summary, {}),
])
def test_admin_endpoints_require_master(tmp_path: Path, handler: Any, kw: dict[str, Any]) -> None:
    p = _tiered(tmp_path, _Up())
    with pytest.raises(HTTPException) as e:
        handler(_areq(p, None), **kw)
    assert e.value.status_code == 401
    with pytest.raises(HTTPException) as e:
        handler(_areq(p, "user"), **kw)
    assert e.value.status_code == 403


def test_admin_status(tmp_path: Path) -> None:
    p = _shadow(tmp_path, _Up())
    out = routes_routing.routing_status(_areq(p))
    # NAIE 5 added `classifier` (covered in test_naie_classifier); the old keys do not change
    assert out.pop("classifier")["implementation"] == "heuristic"
    assert out == {
        "shadow": True,
        "max_total_attempts": 4,
        "ttft_timeout_s": 0.0,
        "retention_days": 30,
    }


def test_admin_decisions_filters_pagination_and_parsing(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    p.store.create_user("u2", "u2@x.com", "h", "user", "g1", str(tmp_path / "h2"))
    _seed(p)
    req = _areq(p)
    out = routes_routing.routing_decisions(req)
    assert [i["id"] for i in out["items"]] == [4, 3, 2, 1] and out["next_before_id"] is None
    first = out["items"][-1]
    assert first["candidates"] == {"ranked": [{"model": "cheap"}], "discarded": []}
    assert "candidates_json" not in first and first["user_email"] == "u1@x.com"
    assert out["items"][1]["user_email"] == "u2@x.com" and out["items"][1]["candidates"] is None
    # cursor pagination
    page1 = routes_routing.routing_decisions(req, limit=3)
    assert [i["id"] for i in page1["items"]] == [4, 3, 2] and page1["next_before_id"] == 2
    page2 = routes_routing.routing_decisions(req, limit=3, before_id=page1["next_before_id"])
    assert [i["id"] for i in page2["items"]] == [1] and page2["next_before_id"] is None
    # filters
    ids = lambda **k: [i["id"] for i in routes_routing.routing_decisions(req, **k)["items"]]  # noqa: E731
    assert ids(session_id="a") == [2, 1]
    assert ids(user_id="u2") == [3]
    assert ids(model="cheap") == [4, 1]
    assert ids(source="affinity") == [2]
    assert ids(status="error") == [3]
    assert ids(model="cheap", status="ok") == [1]
    assert len(routes_routing.routing_decisions(req, limit=0)["items"]) == 1  # min. limit 1


def test_admin_summary_maths(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    _seed(p)
    s = routes_routing.routing_summary(_areq(p), days=7)
    assert s["total"] == 3  # the 20-day-old one falls outside the window
    assert s["by_model"] == [
        {"model": "cheap", "count": 1, "est_usd": pytest.approx(0.1), "actual_usd": pytest.approx(0.08)},
        {"model": "mid", "count": 1, "est_usd": pytest.approx(0.3), "actual_usd": pytest.approx(0.2)},
        {"model": "smart", "count": 1, "est_usd": pytest.approx(0.5), "actual_usd": 0.0},
    ]
    assert s["by_source"] == {"classified": 1, "affinity": 1, "explicit": 1}
    assert s["by_policy"] == {"economy": 2, "none": 1}
    assert s["fallback_rate"] == pytest.approx(1 / 3)
    assert s["avg_attempts"] == pytest.approx(8 / 3)
    assert s["error_rate"] == pytest.approx(1 / 3)
    assert s["shadow"] == {"compared": 2, "agree": 1, "disagree": 1}
    wide = routes_routing.routing_summary(_areq(p), days=30)
    assert wide["total"] == 4 and wide["by_policy"]["balanced"] == 1
    empty = routes_routing.routing_summary(_areq(_tiered(tmp_path / "e", _Up())))
    assert empty["total"] == 0 and empty["fallback_rate"] == 0.0 and empty["by_model"] == []
