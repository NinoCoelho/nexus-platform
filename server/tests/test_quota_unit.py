# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Unit — engine de quota: mensal + gates semanais + resets (brief §7)."""

from __future__ import annotations

import datetime as _dt

import pytest

from nexus_platform_server.db import PlatformStore
from nexus_platform_server.quota import QuotaEngine, QuotaResetDenied

NOW = _dt.datetime(2026, 12, 13, 12, 0, tzinfo=_dt.UTC)  # domingo, W50


def make_engine(tmp_path):
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan(
        plan_id="p1",
        name="team",
        quota_monthly_usd=1.00,
        gate_weekly_pct=25,
        resets_per_month=1,
        reset_release_pct=20,
        reset_source="pool",
    )
    plan = store.get_plan("p1")
    store.create_user("u1", "u1@x.com", "h", "user", "p1", "/tmp/h1")
    return store, engine, plan


def test_weekly_gate_blocks_while_monthly_has_room(tmp_path):
    store, engine, plan = make_engine(tmp_path)
    assert engine.check_and_reserve("u1", plan, 0.12, NOW).allowed
    engine.reconcile("u1", 0.12, 0.18, model="m", input_tokens=100, output_tokens=100, now=NOW)
    # semana gasta 0.18; est 0.12 → 0.30 > gate 0.25 ⇒ semanal
    decision = engine.check_and_reserve("u1", plan, 0.12, NOW)
    assert not decision.allowed
    assert decision.gate == "weekly"
    assert decision.resets_left == 1


def test_monthly_block_labeled_monthly_even_with_gate_100(tmp_path):
    store, engine, _ = make_engine(tmp_path)
    store.create_plan("p2", "monthly", 1.00, 100, 0, 20, "pool")
    plan2 = store.get_plan("p2")
    store.create_user("u2", "u2@x.com", "h", "user", "p2", "/tmp/h2")
    for _ in range(5):
        assert engine.check_and_reserve("u2", plan2, 0.12, NOW).allowed
        engine.reconcile("u2", 0.12, 0.18, model="m", now=NOW)
    assert float(engine.snapshot("u2", plan2, NOW)["consumed_usd"]) == pytest.approx(0.90)
    decision = engine.check_and_reserve("u2", plan2, 0.12, NOW)
    assert not decision.allowed
    assert decision.gate == "monthly"


def test_reset_releases_current_week_and_recalcs_following(tmp_path):
    store, engine, plan = make_engine(tmp_path)
    engine.check_and_reserve("u1", plan, 0.12, NOW)
    engine.reconcile("u1", 0.12, 0.18, model="m", now=NOW)
    assert not engine.check_and_reserve("u1", plan, 0.12, NOW).allowed

    result = engine.reset("u1", actor="self", now=NOW)
    assert result["released_usd"] == pytest.approx(0.20)
    assert result["resets_left"] == 0
    # gate da semana corrente sobe para cobrir gasto + released (pool: total fixo)
    snap = engine.snapshot("u1", plan, NOW)
    assert snap["week_gate_usd"] == pytest.approx(0.38)
    # semanas seguintes recalculadas: restante 0.82 / 4 semanas ≈ 0.205
    nxt = "2026-W51"
    assert snap["gates"][nxt] == pytest.approx(0.205)
    # destravou a semana corrente
    assert engine.check_and_reserve("u1", plan, 0.12, NOW).allowed
    engine.reconcile("u1", 0.12, 0.18, model="m", now=NOW)


def test_resets_exhausted(tmp_path):
    store, engine, plan = make_engine(tmp_path)
    engine.check_and_reserve("u1", plan, 0.05, NOW)
    engine.reset("u1", actor="self", now=NOW)
    with pytest.raises(QuotaResetDenied) as exc:
        engine.reset("u1", actor="self", now=NOW)
    assert exc.value.reason == "resets_exhausted"


def test_reset_source_extra_grows_allowance(tmp_path):
    store, engine, _ = make_engine(tmp_path)
    store.create_plan("p3", "extra", 1.00, 25, 1, 50, "extra")
    plan3 = store.get_plan("p3")
    store.create_user("u3", "u3@x.com", "h", "user", "p3", "/tmp/h3")
    result = engine.reset("u3", actor="admin", now=NOW)
    assert result["source"] == "extra"
    snap = engine.snapshot("u3", plan3, NOW)
    assert snap["allowance_usd"] == pytest.approx(1.50)
    # admin não consome a cota do usuário
    assert snap["resets_used"] == 0


def test_unlimited_plan_has_no_gates(tmp_path):
    store, engine, _ = make_engine(tmp_path)
    store.create_user("u4", "u4@x.com", "h", "user", None, "/tmp/h4")
    decision = engine.check_and_reserve("u4", None, 999.0, NOW)
    assert decision.allowed
    snap = engine.snapshot("u4", None, NOW)
    assert snap["unlimited"] is True


def test_concurrent_reservations_dont_pierce_quota(tmp_path):
    """Duas sessões simultâneas: reservas somam antes de qualquer reconcile."""
    store, engine, plan = make_engine(tmp_path)
    store.create_plan("p5", "tight", 1.00, 100, 0, 20, "pool")
    plan5 = store.get_plan("p5")
    store.create_user("u5", "u5@x.com", "h", "user", "p5", "/tmp/h5")
    # 8 chamadas de 0.15 reservadas 2 a 2 (est 0.15, real 0.15 — sem folga)
    for _ in range(3):
        assert engine.check_and_reserve("u5", plan5, 0.30, NOW).allowed
    first, second = engine.check_and_reserve("u5", plan5, 0.30, NOW), engine.check_and_reserve(
        "u5", plan5, 0.30, NOW
    )
    # 0.90 consumido + 0.30 + 0.30 > 1.00 ⇒ pelo menos a segunda nega
    assert first.allowed != second.allowed or first.allowed is False
    engine.reconcile("u5", 0.30, 0.30, model="m", now=NOW)
    engine.reconcile("u5", 0.30, 0.30, model="m", now=NOW)
    assert float(engine.snapshot("u5", plan5, NOW)["consumed_usd"]) <= 1.00 + 1e-6


def test_release_on_upstream_failure(tmp_path):
    store, engine, plan = make_engine(tmp_path)
    assert engine.check_and_reserve("u1", plan, 0.20, NOW).allowed
    engine.release("u1", 0.20, NOW)
    snap = engine.snapshot("u1", plan, NOW)
    assert snap["reserved_usd"] == pytest.approx(0.0)
    assert snap["consumed_usd"] == pytest.approx(0.0)
