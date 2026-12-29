"""Action items of a finished meeting → optional kanban cards / calendar events.

Nothing is created unless the user picks a destination: ``extract`` only *proposes* items (from the
report the model just wrote), ``targets`` lists the boards and calendars that exist, and ``send``
creates cards/events deterministically (no LLM, no agent loop) in the destination the user chose.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import re
from typing import Awaitable, Callable

log = logging.getLogger(__name__)
Complete = Callable[[str, str, bool], Awaitable[str]]

MAX_ITEMS = 20
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_SYSTEM = (
    "You extract ACTION ITEMS from a meeting report. Reply with ONLY a JSON array (no prose, no code fence) of "
    '{"title": str, "owner": str|null, "due": "YYYY-MM-DD"|null, "context": str}. '
    "Include only real commitments or tasks stated in the report (the 'Itens de ação' section first); never invent "
    "owners or dates: use null when the report does not say. A relative date (\"sexta\", \"next week\") becomes a "
    "date only if the meeting date makes it unambiguous. 'title' is an imperative sentence in the report's language, "
    f"at most 120 characters. At most {MAX_ITEMS} items; [] when there are none."
)


def clean_items(raw: object) -> list[dict]:
    """Keeps only well-formed items; invalid dates are dropped (the item stays, dateless)."""
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for it in raw:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()[:120]
        if not title:
            continue
        due = it.get("due")
        due = due.strip() if isinstance(due, str) and _DATE.match(due.strip()) else None
        if due:
            try:
                _dt.date.fromisoformat(due)
            except ValueError:
                due = None
        owner = it.get("owner")
        out.append({
            "title": title,
            "owner": owner.strip()[:60] if isinstance(owner, str) and owner.strip() else None,
            "due": due,
            "context": str(it.get("context") or "").strip()[:300],
        })
        if len(out) >= MAX_ITEMS:
            break
    return out


async def extract(complete: Complete, report: str, date: str) -> list[dict]:
    """Best-effort: any failure means no proposal, never an error for the meeting."""
    try:
        raw = await complete(_SYSTEM, f"Meeting date: {date}\n\nREPORT:\n{report}", True)
        text = raw.strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("json").strip()
        start, end = text.find("["), text.rfind("]")
        if start < 0 or end < start:
            return []
        return clean_items(json.loads(text[start : end + 1]))
    except Exception as exc:  # noqa: BLE001
        log.warning("[meeting] action extraction failed: %s", exc)
        return []


def targets() -> dict:
    """Boards (with their lanes) and calendars the user can send items to."""
    from .. import vault_calendar, vault_kanban

    boards = []
    for b in vault_kanban.list_boards():
        try:
            lanes = [{"id": ln.id, "title": ln.title} for ln in vault_kanban.read_board(b["path"]).lanes]
        except Exception:  # noqa: BLE001
            continue
        boards.append({"path": b["path"], "title": b["title"], "lanes": lanes})
    cals = [{"path": c.path, "title": c.title} for c in vault_calendar.list_calendars()]
    return {"boards": boards, "calendars": cals}


def _card_body(it: dict, meeting_id: str) -> str:
    parts = []
    if it.get("owner"):
        parts.append(f"Responsável: {it['owner']}")
    if it.get("due"):
        parts.append(f"Prazo: {it['due']}")
    if it.get("context"):
        parts.append(it["context"])
    parts.append(f"Origem: reunião {meeting_id}")
    return "\n".join(parts)


def send(items: list[dict], meeting_id: str, *, board: str | None = None, lane: str | None = None,
         calendar: str | None = None) -> dict:
    """Creates a card per item in ``board``/``lane`` and, for items with a date, an all-day event in ``calendar``.

    Items without a date never become events. Returns counts plus per-item errors (one failure
    does not stop the others).
    """
    from .. import vault_calendar, vault_kanban

    items = clean_items(items)
    cards = events = 0
    errors: list[str] = []
    for it in items:
        if board and lane:
            try:
                vault_kanban.add_card(board, lane, it["title"], _card_body(it, meeting_id),
                                      actor=os.environ.get("NEXUS_USER_EMAIL", "").strip().lower() or "user")
                cards += 1
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{it['title']}: {exc}")
        if calendar and it["due"]:
            try:
                vault_calendar.add_event(
                    calendar, title=it["title"], start=f"{it['due']}T00:00:00Z", all_day=True,
                    body=_card_body(it, meeting_id),
                )
                events += 1
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{it['title']}: {exc}")
    return {"cards": cards, "events": events, "errors": errors}
