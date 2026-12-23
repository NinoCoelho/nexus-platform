# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Event CRUD on vault calendars."""

from __future__ import annotations

import os
import uuid
from typing import Any

from .. import assignments
from .. import shared_mounts as _shared
from .calendars import read_calendar, write_calendar
from .models import EVENT_STATUSES, EVENT_TRIGGERS, Calendar, Event
from .recurrence import add_duration


def find_event(cal: Calendar, event_id: str) -> tuple[Event, int] | None:
    for idx, ev in enumerate(cal.events):
        if ev.id == event_id:
            return ev, idx
    return None


def effective_trigger(event: Event, cal: Calendar) -> str:
    """Resolve the effective trigger mode for an event ('on_start' or 'off')."""
    if event.trigger in EVENT_TRIGGERS:
        return event.trigger
    return "on_start" if cal.auto_trigger else "off"


def effective_model(event: Event, cal: Calendar) -> str | None:
    """Per-event model override → calendar default → agent default (None)."""
    if event.model and event.model.strip():
        return event.model.strip()
    if cal.default_model:
        return cal.default_model
    return None


_HHMM_RE = __import__("re").compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _validate_hhmm(value: str | None, field: str) -> None:
    if value is None or value == "":
        return
    if not _HHMM_RE.match(value):
        raise ValueError(f"{field} must be 'HH:MM' (24-hour); got {value!r}")


def _validate_fire_every(value: int | None) -> None:
    if value is None:
        return
    if not isinstance(value, int) or value < 1 or value > 1440:
        raise ValueError(f"fire_every_min must be 1..1440; got {value!r}")



def _current_user_email() -> str | None:
    return os.environ.get("NEXUS_USER_EMAIL", "").strip().lower() or None


def _clean_bot(raw: Any) -> str | None:
    """Normalise a bot handle (``@x``/``bot:x``/``x`` -> ``x``); empty clears."""
    h = str(raw or "").strip()
    if h.lower().startswith("bot:"):
        h = h[4:]
    h = h.strip().lstrip("@").lower()
    return h or None

@_shared.locked
def add_event(
    path: str,
    *,
    title: str,
    start: str,
    end: str | None = None,
    body: str = "",
    trigger: str | None = None,
    rrule: str | None = None,
    all_day: bool = False,
    status: str = "scheduled",
    fire_from: str | None = None,
    fire_to: str | None = None,
    fire_every_min: int | None = None,
    model: str | None = None,
    assignee: str | None = None,
    remind_before_min: int | None = None,
    people: list[str] | None = None,
    grant_access: bool = False,
    bot: str | None = None,
) -> Event:
    if status not in EVENT_STATUSES:
        raise ValueError(f"invalid status {status!r}; allowed: {sorted(EVENT_STATUSES)}")
    if trigger is not None and trigger not in EVENT_TRIGGERS:
        raise ValueError(f"invalid trigger {trigger!r}; allowed: {sorted(EVENT_TRIGGERS)}")
    _validate_hhmm(fire_from, "fire_from")
    _validate_hhmm(fire_to, "fire_to")
    _validate_fire_every(fire_every_min)
    cal = read_calendar(path)
    refs = assignments.new_refs(people)
    bot_handle = _clean_bot(bot)
    if bot_handle:
        assignments.check_bots([bot_handle])
    event_id = str(uuid.uuid4())
    assignments.check("calendar_event", path, event_id, title, refs, grant=grant_access)
    event = Event(
        id=event_id,
        title=title,
        start=start,
        end=end,
        body=body,
        status=status,
        trigger=trigger,
        rrule=rrule,
        all_day=all_day,
        fire_from=fire_from,
        fire_to=fire_to,
        fire_every_min=fire_every_min,
        model=(model.strip() if isinstance(model, str) and model.strip() else None),
        assignee=(assignee.strip() if isinstance(assignee, str) and assignee.strip() else None),
        remind_before_min=remind_before_min,
        people=[p.strip().lower() for p in (people or []) if p and p.strip()],
        bot=bot_handle,
        bot_owner=_current_user_email() if bot_handle else None,
    )
    cal.events.append(event)
    write_calendar(path, cal)
    assignments.notify("calendar_event", path, event.id, event.title, refs, due=event.start,
                         grant=grant_access)
    return event


@_shared.locked
def update_event(path: str, event_id: str, updates: dict[str, Any]) -> Event:
    cal = read_calendar(path)
    found = find_event(cal, event_id)
    if found is None:
        raise KeyError(f"event {event_id!r} not found")
    ev, _ = found
    if "title" in updates:
        ev.title = str(updates["title"])
    if "body" in updates:
        ev.body = str(updates["body"])
    if "start" in updates:
        ev.start = str(updates["start"])
    if "end" in updates:
        v = updates["end"]
        ev.end = str(v) if v else None
    if "session_id" in updates:
        v = updates["session_id"]
        ev.session_id = str(v) if v else None
    if "status" in updates:
        v = updates["status"]
        if v in EVENT_STATUSES:
            ev.status = v
        else:
            raise ValueError(f"invalid status {v!r}; allowed: {sorted(EVENT_STATUSES)}")
    if "trigger" in updates:
        v = updates["trigger"]
        if v in (None, ""):
            ev.trigger = None
        elif v in EVENT_TRIGGERS:
            ev.trigger = v
        else:
            raise ValueError(f"invalid trigger {v!r}; allowed: {sorted(EVENT_TRIGGERS)}")
    if "rrule" in updates:
        v = updates["rrule"]
        ev.rrule = str(v) if v else None
    if "all_day" in updates:
        ev.all_day = bool(updates["all_day"])
    if "fire_from" in updates:
        v = updates["fire_from"]
        _validate_hhmm(v if isinstance(v, str) and v else None, "fire_from")
        ev.fire_from = v if v else None
    if "fire_to" in updates:
        v = updates["fire_to"]
        _validate_hhmm(v if isinstance(v, str) and v else None, "fire_to")
        ev.fire_to = v if v else None
    if "fire_every_min" in updates:
        v = updates["fire_every_min"]
        if v in (None, "", 0):
            ev.fire_every_min = None
        else:
            iv = int(v)
            _validate_fire_every(iv)
            ev.fire_every_min = iv
    if "model" in updates:
        v = updates["model"]
        ev.model = str(v).strip() if v and str(v).strip() else None
    if "assignee" in updates:
        v = updates["assignee"]
        ev.assignee = str(v).strip() if v and str(v).strip() else None
    if "completed_occurrences" in updates:
        v = updates["completed_occurrences"]
        if not isinstance(v, list):
            raise ValueError("completed_occurrences must be a list of ISO strings")
        ev.completed_occurrences = [str(x) for x in v if x]
    if "complete_occurrence" in updates:
        v = updates["complete_occurrence"]
        if v:
            iso = str(v).strip()
            if iso and iso not in ev.completed_occurrences:
                ev.completed_occurrences.append(iso)
    if "uncomplete_occurrence" in updates:
        v = updates["uncomplete_occurrence"]
        if v:
            iso = str(v).strip()
            ev.completed_occurrences = [
                x for x in ev.completed_occurrences if x != iso
            ]
    added: list[str] = []
    if "people" in updates:
        raw = updates["people"] or []
        if isinstance(raw, str):
            raw = [x for x in raw.split(",")]
        before = list(ev.people)
        ev.people = [str(x).strip().lower() for x in raw if str(x).strip()]
        added = assignments.new_refs(ev.people, before)
        assignments.check("calendar_event", path, ev.id, ev.title, added,
                          grant=bool(updates.get("grant_access")))
    if "bot" in updates:
        before_bot = ev.bot
        new_bot = _clean_bot(updates["bot"])
        if new_bot and new_bot != ev.bot:
            assignments.check_bots([new_bot])
        ev.bot = new_bot
        if not new_bot:
            ev.bot_owner = None
        elif new_bot != before_bot:
            ev.bot_owner = _current_user_email()
    if "remind_before_min" in updates:
        v = updates["remind_before_min"]
        if v is None or v == "":
            ev.remind_before_min = None
        else:
            ev.remind_before_min = int(v)
    write_calendar(path, cal)
    assignments.notify("calendar_event", path, ev.id, ev.title, added, due=ev.start,
                         grant=bool(updates.get("grant_access")))
    return ev


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@_shared.locked
def complete_event(path: str, event_id: str, by: str | None = None,
                   occurrence: str | None = None) -> Event:
    """Mark an event completed by a person.

    One-off events become ``status=done``. Recurring events need ``occurrence`` (the UTC ISO
    start of the instance) and only that instance is recorded in ``completed_occurrences``,
    so the other occurrences keep firing. ``completed_by/at`` hold the latest completion.
    """
    cal = read_calendar(path)
    found = find_event(cal, event_id)
    if found is None:
        raise KeyError(f"event {event_id!r} not found")
    ev, _ = found
    if ev.rrule:
        iso = (occurrence or "").strip()
        if not iso:
            raise ValueError("`occurrence` is required to complete a recurring event")
        if iso in ev.completed_occurrences:
            return ev
        ev.completed_occurrences.append(iso)
    else:
        if ev.status == "done" and ev.completed_at:
            return ev
        ev.status = "done"
    ev.completed_at = _now_iso()
    ev.completed_by = (by or "").strip().lower() or None
    write_calendar(path, cal)
    assignments.notify_completion("calendar_event", path, ev.id, ev.title,
                                  ev.people, by=by, due=ev.start)
    return ev


@_shared.locked
def reopen_event(path: str, event_id: str, by: str | None = None,
                 occurrence: str | None = None) -> Event:
    """Undo :func:`complete_event` (one-off: back to ``scheduled``; recurring: that occurrence)."""
    cal = read_calendar(path)
    found = find_event(cal, event_id)
    if found is None:
        raise KeyError(f"event {event_id!r} not found")
    ev, _ = found
    if ev.rrule:
        iso = (occurrence or "").strip()
        if not iso:
            raise ValueError("`occurrence` is required to reopen a recurring event")
        ev.completed_occurrences = [x for x in ev.completed_occurrences if x != iso]
        if not ev.completed_occurrences:
            ev.completed_at = ev.completed_by = None
    else:
        if ev.status == "done":
            ev.status = "scheduled"
        ev.completed_at = ev.completed_by = None
    write_calendar(path, cal)
    return ev


@_shared.locked
def move_event(
    path: str,
    event_id: str,
    new_start: str,
    new_end: str | None = None,
) -> Event:
    """Reschedule an event. If ``new_end`` is omitted, preserve duration."""
    cal = read_calendar(path)
    found = find_event(cal, event_id)
    if found is None:
        raise KeyError(f"event {event_id!r} not found")
    ev, _ = found
    if new_end is None and ev.end:
        new_end = add_duration(ev.start, ev.end, new_start)
    ev.start = new_start
    if new_end is not None:
        ev.end = new_end
    write_calendar(path, cal)
    return ev


@_shared.locked
def delete_event(path: str, event_id: str) -> None:
    cal = read_calendar(path)
    found = find_event(cal, event_id)
    if found is None:
        raise KeyError(f"event {event_id!r} not found")
    _, idx = found
    cal.events.pop(idx)
    write_calendar(path, cal)


@_shared.locked
def fire_event(path: str, event_id: str, *, session_id: str) -> Event:
    """Mark an event as triggered with a linked session id (atomic write)."""
    return update_event(path, event_id, {"status": "triggered", "session_id": session_id})
