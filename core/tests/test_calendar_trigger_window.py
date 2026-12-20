"""calendar_trigger: intra-day fire window, dispatch failure handling."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from platform_core.heartbeat_drivers.calendar_trigger import driver as d

NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)


def _ev(**kw):
    base = dict(id="e1", start="2026-03-10", rrule=None, fire_from="09:00", fire_to="18:00", fire_every_min=30)
    base.update(kw)
    return SimpleNamespace(**base)


def _cal(tz="UTC"):
    return SimpleNamespace(timezone=tz)


class Disp:
    def __init__(self, exc=None, delay=0):
        self.calls, self.exc, self.delay = [], exc, delay

    async def __call__(self, **kw):
        self.calls.append(kw)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.exc:
            raise self.exc
        return {"session_id": "sess"}


class VC:
    def __init__(self):
        self.updates = []

    def update_event(self, path, eid, patch):
        self.updates.append((path, eid, patch))


async def _fw(ev, now=NOW, fired=None, disp=None, cal=None):
    fired = {} if fired is None else fired
    disp = disp or Disp()
    await d._handle_fire_window(ev, cal or _cal(), "Calendars/a.md", now, fired, disp, VC())
    return fired, disp


async def test_fires_inside_window_and_records_time():
    fired, disp = await _fw(_ev())
    assert len(disp.calls) == 1 and disp.calls[0]["event_id"] == "e1"
    assert fired["e1"] == "2026-03-10T12:00:00Z"


async def test_does_not_fire_before_or_after_window():
    _, disp = await _fw(_ev(), now=datetime(2026, 3, 10, 8, 59, tzinfo=UTC))
    assert disp.calls == []
    _, disp = await _fw(_ev(), now=datetime(2026, 3, 10, 18, 1, tzinfo=UTC))
    assert disp.calls == []


async def test_window_edges_are_inclusive():
    for h, m in ((9, 0), (18, 0)):
        _, disp = await _fw(_ev(), now=datetime(2026, 3, 10, h, m, tzinfo=UTC))
        assert len(disp.calls) == 1


async def test_interval_dedup_between_ticks():
    fired = {"e1": "2026-03-10T11:45:00Z"}
    _, disp = await _fw(_ev(), fired=fired)  # 15 min < 30
    assert disp.calls == []
    fired = {"e1": "2026-03-10T11:30:00Z"}
    _, disp = await _fw(_ev(), fired=fired)  # exactly due
    assert len(disp.calls) == 1


async def test_event_on_another_day_does_not_fire():
    _, disp = await _fw(_ev(start="2026-03-09"))
    assert disp.calls == []


async def test_window_uses_calendar_timezone():
    # 12:00 UTC == 09:00 America/Sao_Paulo (UTC-3): inside 09-18 local; 23:00 UTC is 20:00 local: outside
    ev = _ev()
    _, disp = await _fw(ev, cal=_cal("America/Sao_Paulo"))
    assert len(disp.calls) == 1
    _, disp = await _fw(ev, now=datetime(2026, 3, 10, 23, 0, tzinfo=UTC), cal=_cal("America/Sao_Paulo"))
    assert disp.calls == []


@pytest.mark.parametrize("fr,to", [("nine", "18:00"), ("09:00", None), ("", "")])
async def test_malformed_window_times_are_ignored(fr, to):
    _, disp = await _fw(_ev(fire_from=fr, fire_to=to))
    assert disp.calls == []


async def test_unparseable_start_is_ignored():
    _, disp = await _fw(_ev(start="garbage"))
    assert disp.calls == []


async def test_failed_dispatch_not_recorded_so_it_retries():
    fired, disp = await _fw(_ev(), disp=Disp(exc=RuntimeError("x")))
    assert fired == {} and len(disp.calls) == 1


async def test_dispatch_timeout_not_recorded(monkeypatch):
    monkeypatch.setattr(d, "_DISPATCH_TIMEOUT", 0.01)
    fired, _ = await _fw(_ev(), disp=Disp(delay=1))
    assert fired == {}


async def test_single_dispatch_failure_marks_event_failed():
    vc = VC()
    await d._dispatch_event("p.md", _ev(), Disp(exc=RuntimeError("x")), vc)
    assert vc.updates == [("p.md", "e1", {"status": "failed"})]


async def test_single_dispatch_timeout_marks_event_failed(monkeypatch):
    monkeypatch.setattr(d, "_DISPATCH_TIMEOUT", 0.01)
    vc = VC()
    await d._dispatch_event("p.md", _ev(), Disp(delay=1), vc)
    assert vc.updates[0][2] == {"status": "failed"}


async def test_single_dispatch_success_leaves_status():
    vc = VC()
    disp = Disp()
    await d._dispatch_event("p.md", _ev(), disp, vc, occurrence_start="X")
    assert vc.updates == [] and disp.calls[0]["occurrence_start"] == "X"


def test_parse_helpers():
    assert d._parse_iso("2026-01-01T00:00:00Z") == datetime(2026, 1, 1, tzinfo=UTC)
    assert d._parse_iso("nope") is None and d._parse_iso(None) is None and d._parse_iso("") is None
    assert d._parse_date("2026-01-01") == datetime(2026, 1, 1, tzinfo=UTC)
    assert d._parse_date("01/01/2026") is None
    assert str(d._zone("Not/AZone")) == "UTC"
