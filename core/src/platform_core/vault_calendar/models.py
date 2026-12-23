# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dataclasses for calendar entities and the is_calendar_file predicate."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

CALENDAR_PLUGIN_KEY = "calendar-plugin"

# Status owned by: scheduled (initial) → triggered (driver fired) →
# done/failed (background turn finished); missed (catch-up); cancelled (user).
EVENT_STATUSES = {"scheduled", "triggered", "done", "failed", "missed", "cancelled"}

# trigger="on_start" means the heartbeat driver fires the event when its start
# time arrives. trigger="off" suppresses auto-firing for this specific event,
# overriding the calendar-level auto_trigger default. Absent → inherit.
EVENT_TRIGGERS = {"on_start", "off"}

# Sentinel value of ``Event.assignee`` that opts an event into agent dispatch.
# Any other (or missing) value means the event is a plain calendar entry —
# the heartbeat driver will not fire it.
ASSIGNEE_AGENT = "agent"


@dataclass
class Event:
    id: str
    title: str
    start: str  # ISO-8601 UTC ("...Z") or "YYYY-MM-DD" for all-day
    end: str | None = None  # same shape as start; optional
    body: str = ""
    status: str = "scheduled"
    trigger: str | None = None  # None=inherit; "on_start" | "off"
    rrule: str | None = None  # iCal RRULE string (e.g. "FREQ=WEEKLY;BYDAY=MO")
    session_id: str | None = None
    all_day: bool = False
    # Fire-window fields — only meaningful for all_day events. When set, the
    # heartbeat driver fires the event repeatedly during the window
    # [fire_from, fire_to] in the calendar's local timezone, every
    # fire_every_min minutes. Useful for "during business hours, check news
    # every 30 min" rotines without modelling each tick as its own event.
    fire_from: str | None = None  # "HH:MM" local time
    fire_to: str | None = None  # "HH:MM" local time
    fire_every_min: int | None = None
    # Specific model id to use when the agent runs this event. Falls back to
    # the calendar's ``default_model``, then the agent's configured default.
    model: str | None = None
    # Who/what runs this event. Comma-separated roles:
    #   "agent"      — heartbeat-driven agent dispatch
    #   "user"       — alarm notification to the user
    #   "agent,user" — both
    # None or ""    — plain calendar entry (no auto-fire, no alarm).
    assignee: str | None = None
    # Per-occurrence completion log for recurring events. Stores UTC ISO
    # ``occurrence_start`` strings. Lets one instance of a recurring event
    # be marked done without flipping the parent ``status`` (which would
    # cascade to every other expanded occurrence). Also gates the driver:
    # an entry here means "skip this occurrence." Always empty for
    # non-recurring events.
    completed_occurrences: list[str] = field(default_factory=list)
    # Minutes before event start to fire the user alarm. None = no alarm.
    # 0 = alarm fires exactly at event start time.
    remind_before_min: int | None = None
    # Other users (e-mails) this event is assigned to; they are notified and, in a shared
    # calendar, can interact with it. Free-text roles stay in ``assignee``.
    people: list[str] = field(default_factory=list)
    # @handle (no "@") of the bot this event is assigned to: it runs the event when it fires.
    bot: str | None = None
    # E-mail of whoever assigned the bot: bots are per-user, so in a shared calendar only that
    # user's worker fires the event (every member's worker sees the file).
    bot_owner: str | None = None
    # Human completion: when/who last completed it (one-off: the event; recurring: the most
    # recent occurrence, whose instant lives in ``completed_occurrences``).
    completed_at: str | None = None  # ISO-8601 UTC
    completed_by: str | None = None  # e-mail

    @property
    def is_agent_assigned(self) -> bool:
        if self.bot:
            return True
        if not self.assignee:
            return False
        return "agent" in (a.strip() for a in self.assignee.split(","))

    @property
    def has_user_alarm(self) -> bool:
        if not self.assignee:
            return False
        return "user" in (a.strip() for a in self.assignee.split(","))

    @property
    def alarm_lead_seconds(self) -> int:
        if self.remind_before_min is None:
            return 0
        return self.remind_before_min * 60

    @property
    def has_fire_window(self) -> bool:
        return bool(self.all_day and self.fire_from and self.fire_to and self.fire_every_min)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "start": self.start,
            "status": self.status,
            "all_day": self.all_day,
        }
        if self.end:
            out["end"] = self.end
        if self.body:
            out["body"] = self.body
        if self.trigger is not None:
            out["trigger"] = self.trigger
        if self.rrule:
            out["rrule"] = self.rrule
        if self.session_id:
            out["session_id"] = self.session_id
        if self.fire_from:
            out["fire_from"] = self.fire_from
        if self.fire_to:
            out["fire_to"] = self.fire_to
        if self.fire_every_min:
            out["fire_every_min"] = self.fire_every_min
        if self.model:
            out["model"] = self.model
        if self.assignee:
            out["assignee"] = self.assignee
        if self.completed_occurrences:
            out["completed_occurrences"] = list(self.completed_occurrences)
        if self.remind_before_min is not None:
            out["remind_before_min"] = self.remind_before_min
        if self.people:
            out["people"] = list(self.people)
        if self.bot:
            out["bot"] = self.bot
        if self.bot_owner:
            out["bot_owner"] = self.bot_owner
        if self.completed_at:
            out["completed_at"] = self.completed_at
            if self.completed_by:
                out["completed_by"] = self.completed_by
        return out


@dataclass
class Calendar:
    title: str
    events: list[Event] = field(default_factory=list)
    frontmatter: dict[str, Any] = field(default_factory=dict)

    @property
    def calendar_prompt(self) -> str | None:
        v = self.frontmatter.get("calendar_prompt")
        return str(v) if v else None

    @property
    def timezone(self) -> str:
        v = self.frontmatter.get("timezone")
        return str(v) if v else "UTC"

    @property
    def auto_trigger(self) -> bool:
        # default: True (auto-fire events unless explicitly disabled)
        v = self.frontmatter.get("auto_trigger")
        if v is None:
            return True
        return bool(v)

    @property
    def default_duration_min(self) -> int:
        v = self.frontmatter.get("default_duration_min")
        try:
            return int(v) if v is not None else 30
        except (TypeError, ValueError):
            return 30

    @property
    def default_model(self) -> str | None:
        v = self.frontmatter.get("default_model")
        return str(v) if v else None

    @property
    def color(self) -> str | None:
        v = self.frontmatter.get("color")
        return str(v) if v else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "color": self.color,
            "events": [e.to_dict() for e in self.events],
            "calendar_prompt": self.calendar_prompt,
            "timezone": self.timezone,
            "auto_trigger": self.auto_trigger,
            "default_duration_min": self.default_duration_min,
            "default_model": self.default_model,
        }


def is_calendar_file(content: str) -> bool:
    """Return True if the file's frontmatter declares it a calendar."""
    if not content.startswith("---"):
        return False
    end = content.find("\n---", 3)
    if end == -1:
        return False
    try:
        fm = yaml.safe_load(content[3:end]) or {}
    except yaml.YAMLError:
        return False
    return isinstance(fm, dict) and CALENDAR_PLUGIN_KEY in fm
