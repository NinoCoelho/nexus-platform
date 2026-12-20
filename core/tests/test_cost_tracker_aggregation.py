"""CostTracker: migration, incremental cost, windowed aggregation."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from platform_core import cost_tracker as ct


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "s.sqlite"
    c = sqlite3.connect(p)
    c.execute(
        "CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, project_id TEXT, "
        "input_tokens INTEGER, output_tokens INTEGER, updated_at TEXT)"
    )
    c.commit()
    c.close()
    return p


def _ago(days):
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def _add(db, sid, *, project=None, days=0, tin=0, tout=0, model="m", ic=None, oc=None):
    c = sqlite3.connect(db)
    c.execute("INSERT INTO sessions (id, model, project_id, input_tokens, output_tokens, updated_at) "
              "VALUES (?,?,?,?,?,?)", (sid, model, project, tin, tout, _ago(days)))
    if ic is not None:
        c.execute("UPDATE sessions SET input_cost=?, output_cost=? WHERE id=?", (ic, oc, sid))
    c.commit()
    c.close()


@pytest.fixture
def tracker(db, monkeypatch):
    t = ct.CostTracker(db)
    monkeypatch.setattr(ct, "lookup_pricing",
                        lambda m: SimpleNamespace(input_per_million=3.0, output_per_million=15.0) if m == "priced" else None)
    return t


def test_migration_adds_columns_idempotently(db):
    ct.CostTracker(db)
    ct.CostTracker(db)
    cols = [r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(sessions)")]
    assert cols.count("input_cost") == 1 and cols.count("output_cost") == 1


def test_missing_sessions_table_does_not_raise(tmp_path):
    ct.CostTracker(tmp_path / "empty.sqlite")  # warns, no crash


def test_update_cost_is_cumulative_and_priced(tracker, db):
    _add(db, "s1")
    assert tracker.update_session_cost("s1", model="priced", input_tokens=1_000_000, output_tokens=100_000) == (3.0, 1.5)
    tracker.update_session_cost("s1", model="priced", input_tokens=1_000_000, output_tokens=0)
    c = tracker.get_session_cost("s1")
    assert c.input_cost == pytest.approx(6.0) and c.output_cost == pytest.approx(1.5)
    assert c.total_cost == pytest.approx(7.5)


def test_unknown_model_and_zero_tokens_cost_nothing(tracker, db):
    _add(db, "s1")
    assert tracker.update_session_cost("s1", model="free", input_tokens=10**6, output_tokens=10**6) == (0.0, 0.0)
    assert tracker.update_session_cost("s1", model="priced", input_tokens=0, output_tokens=0) == (0.0, 0.0)
    assert tracker.get_session_cost("s1").total_cost == 0.0


def test_update_unknown_session_is_noop(tracker):
    tracker.update_session_cost("ghost", model="priced", input_tokens=1000, output_tokens=0)
    assert tracker.get_session_cost("ghost") is None


def test_session_cost_defaults_model_to_unknown(tracker, db):
    _add(db, "s1", model=None)
    assert tracker.get_session_cost("s1").model == "unknown"


def test_bot_cost_aggregates_only_that_project(tracker, db):
    _add(db, "a", project="p1", tin=10, tout=5, ic=1.0, oc=2.0)
    _add(db, "b", project="p1", tin=1, tout=1, ic=0.5, oc=0.5)
    _add(db, "c", project="p2", ic=100.0, oc=100.0)
    b = tracker.get_bot_cost("p1")
    assert (b.session_count, b.input_tokens, b.output_tokens) == (2, 11, 6)
    assert b.total_cost == pytest.approx(4.0)


def test_bot_cost_empty_project_is_zero(tracker):
    b = tracker.get_bot_cost("none")
    assert (b.total_cost, b.session_count, b.input_tokens) == (0.0, 0, 0)


def test_daily_window_excludes_old_and_groups_newest_first(tracker, db):
    _add(db, "today1", days=0, ic=1.0, oc=1.0, tin=5)
    _add(db, "today2", days=0, ic=1.0, oc=0.0, tin=5)
    _add(db, "d3", days=3, ic=2.0, oc=0.0)
    _add(db, "old", days=40, ic=9.0, oc=9.0)
    out = tracker.get_daily_cost(days=7)
    assert len(out) == 2
    assert out[0].period > out[1].period
    assert out[0].session_count == 2 and out[0].total_cost == pytest.approx(3.0) and out[0].input_tokens == 10


def test_monthly_window_excludes_old(tracker, db):
    _add(db, "now", days=0, ic=1.0, oc=0.0)
    _add(db, "ancient", days=800, ic=5.0, oc=0.0)
    out = tracker.get_monthly_cost(months=3)
    assert [p.total_cost for p in out] == [1.0]
    assert len(out[0].period) == 7


def test_total_cost_and_empty(tracker, db):
    assert tracker.get_total_cost() == 0.0
    _add(db, "a", ic=1.0, oc=2.0)
    _add(db, "b")  # NULL costs
    assert tracker.get_total_cost() == pytest.approx(3.0)


def test_top_sessions_ranking_limit_filter_and_skips_free(tracker, db):
    _add(db, "cheap", project="p1", ic=0.1, oc=0.0)
    _add(db, "dear", project="p1", ic=5.0, oc=5.0)
    _add(db, "other", project="p2", ic=50.0, oc=0.0)
    _add(db, "free", project="p1", ic=0.0, oc=0.0)
    assert [s.session_id for s in tracker.get_top_sessions_by_cost()] == ["other", "dear", "cheap"]
    assert [s.session_id for s in tracker.get_top_sessions_by_cost(limit=1)] == ["other"]
    assert [s.session_id for s in tracker.get_top_sessions_by_cost(project_id="p1")] == ["dear", "cheap"]


def test_all_bots_cost_sorted_and_skips_unprojected(tracker, db):
    _add(db, "a", project="p1", ic=1.0, oc=0.0)
    _add(db, "b", project="p2", ic=3.0, oc=0.0)
    _add(db, "c", project=None, ic=99.0, oc=0.0)
    assert [b.project_id for b in tracker.get_all_bots_cost()] == ["p2", "p1"]
