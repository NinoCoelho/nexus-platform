"""Calendar alarm persistence (ringing / acknowledged / snoozed)."""

from __future__ import annotations

import pytest

from platform_core.alarm_store import AlarmEntry, AlarmStore


@pytest.fixture
def store(tmp_path):
    return AlarmStore(tmp_path / "alarms.db")


def _e(ev="e1", occ="2026-01-01T10:00:00Z", **kw):
    return AlarmEntry(event_id=ev, occurrence_start=occ, status=kw.pop("status", "ringing"), **kw)


def test_upsert_get_roundtrip_sets_created_at(store):
    store.upsert(_e(calendar_path="Calendars/a.md"))
    got = store.get("e1", "2026-01-01T10:00:00Z")
    assert got.status == "ringing" and got.calendar_path == "Calendars/a.md"
    assert got.created_at and got.created_at.endswith("Z")


def test_get_missing_returns_none(store):
    assert store.get("nope", "x") is None


def test_upsert_updates_status_but_keeps_original_created_at(store):
    store.upsert(_e(created_at="2020-01-01T00:00:00Z"))
    store.upsert(_e(status="snoozed", snoozed_until="2026-01-01T10:05:00Z", created_at="2099-01-01T00:00:00Z"))
    got = store.get("e1", "2026-01-01T10:00:00Z")
    assert got.status == "snoozed" and got.snoozed_until == "2026-01-01T10:05:00Z"
    assert got.created_at == "2020-01-01T00:00:00Z"


def test_occurrences_of_same_event_are_independent(store):
    store.upsert(_e(occ="A"))
    store.upsert(_e(occ="B"))
    store.acknowledge("e1", "A")
    assert [x.occurrence_start for x in store.list_ringing()] == ["B"]


def test_acknowledge_clears_snooze(store):
    store.upsert(_e(status="snoozed", snoozed_until="2026-01-01T11:00:00Z"))
    store.acknowledge("e1", "2026-01-01T10:00:00Z")
    got = store.get("e1", "2026-01-01T10:00:00Z")
    assert got.status == "acknowledged" and got.snoozed_until is None


def test_snooze_then_ready_only_after_deadline(store):
    store.upsert(_e())
    store.snooze("e1", "2026-01-01T10:00:00Z", "2026-01-01T10:10:00Z")
    assert store.list_ringing() == []
    assert store.list_snoozed_ready("2026-01-01T10:09:59Z") == []
    assert len(store.list_snoozed_ready("2026-01-01T10:10:00Z")) == 1


def test_mutations_on_unknown_alarm_are_noops(store):
    store.acknowledge("x", "y")
    store.snooze("x", "y", "z")
    store.delete("x", "y")
    assert store.list_ringing() == []


def test_delete(store):
    store.upsert(_e())
    store.delete("e1", "2026-01-01T10:00:00Z")
    assert store.get("e1", "2026-01-01T10:00:00Z") is None


def test_garbage_collect_removes_old_acked_and_orphans_keeps_recent(store):
    cutoff = "2026-06-01T00:00:00Z"
    store.upsert(_e("old_ack", "2026-01-01T00:00:00Z", status="acknowledged", created_at="2026-01-01T00:00:00Z"))
    store.upsert(_e("new_ack", "2026-07-01T00:00:00Z", status="acknowledged", created_at="2026-07-01T00:00:00Z"))
    store.upsert(_e("orphan_ring", "2026-01-01T00:00:00Z"))
    store.upsert(_e("orphan_snooze", "2026-01-02T00:00:00Z", status="snoozed", snoozed_until="2026-01-02T00:05:00Z"))
    store.upsert(_e("future_ring", "2026-08-01T00:00:00Z"))
    assert store.garbage_collect(cutoff) == 3
    assert store.get("new_ack", "2026-07-01T00:00:00Z")
    assert store.get("future_ring", "2026-08-01T00:00:00Z")
    assert store.list_snoozed_ready("2099-01-01T00:00:00Z") == []


def test_persists_across_reopen(tmp_path):
    AlarmStore(tmp_path / "a.db").upsert(_e())
    assert AlarmStore(tmp_path / "a.db").get("e1", "2026-01-01T10:00:00Z") is not None
