# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Human completion of calendar events (one-off and per recurring occurrence)."""

from __future__ import annotations

import pytest

from platform_core import vault_calendar

from test_kanban_lane_bot import _vault_tmp, bot_home  # noqa: F401


@pytest.fixture()
def cal():
    vault_calendar.create_empty("c.md")
    return "c.md"


def test_one_off_complete_and_reopen_round_trip(cal):
    ev = vault_calendar.add_event(cal, title="dentist", start="2030-01-01T10:00:00Z")
    done = vault_calendar.complete_event(cal, ev.id, "Me@X.co")
    assert done.status == "done" and done.completed_by == "me@x.co" and done.completed_at
    again = vault_calendar.read_calendar(cal).events[0]
    assert (again.status, again.completed_by) == ("done", "me@x.co")
    hit = vault_calendar.query_events(completed=True)
    assert len(hit) == 1 and hit[0]["completed"] is True
    assert vault_calendar.query_events(completed=False) == []
    back = vault_calendar.reopen_event(cal, ev.id)
    assert back.status == "scheduled" and back.completed_at is None
    assert len(vault_calendar.query_events(completed=False)) == 1


def test_recurring_requires_occurrence_and_only_marks_it(cal):
    ev = vault_calendar.add_event(cal, title="standup", start="2030-01-01T09:00:00Z", rrule="FREQ=DAILY")
    with pytest.raises(ValueError):
        vault_calendar.complete_event(cal, ev.id, "me@x.co")
    occ = "2030-01-02T09:00:00Z"
    got = vault_calendar.complete_event(cal, ev.id, "me@x.co", occ)
    assert got.status == "scheduled" and got.completed_occurrences == [occ]
    hits = vault_calendar.query_events(
        from_utc="2030-01-01T00:00:00Z", to_utc="2030-01-04T00:00:00Z", completed=True)
    assert [h["occurrence_start"] for h in hits] == [occ]
    vault_calendar.reopen_event(cal, ev.id, occurrence=occ)
    ev2 = vault_calendar.read_calendar(cal).events[0]
    assert ev2.completed_occurrences == [] and ev2.completed_at is None


def test_person_filter(cal):
    vault_calendar.add_event(cal, title="a", start="2030-01-01T10:00:00Z")
    assert vault_calendar.query_events(person="x@y.co") == []
