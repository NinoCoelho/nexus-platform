# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Automatic card history: every change becomes an event entry among the card's comments.

An event is a :class:`Comment` with ``event`` set. ``event`` is what the web translates; ``text``
is a ready sentence for whoever reads the markdown. Callers mutate the card and record BEFORE
their own ``write_board``, so the change and its history are written together.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .models import Card, Comment

MAX_EVENTS = 100
BODY_MERGE_WINDOW = timedelta(minutes=10)
_MAX_VALUE_CHARS = 200
_TIME = "%Y-%m-%dT%H:%M:%SZ"
_AGENT_FOR = "agent:"

_PRIORITY = {"low": "baixa", "med": "média", "high": "alta", "urgent": "urgente"}
_ERROR = {"iteration_limit": "limite de iterações", "exception": "erro interno",
          "incomplete": "interrompida", "cancelled": "parada manualmente"}


def agent_for(email: str | None) -> str:
    """Actor for something the agent did on behalf of ``email``."""
    return f"{_AGENT_FOR}{email}" if email else "agent"


def snapshot(card: Card) -> dict[str, Any]:
    return {
        "title": card.title, "body": card.body, "due": card.due, "priority": card.priority,
        "labels": list(card.labels), "assignees": list(card.assignees), "status": card.status,
    }


def record_changes(card: Card, before: dict[str, Any], actor: str | None) -> None:
    """Record one event per field that really changed since ``before``."""
    for key in ("title", "due", "priority"):
        old, new = before[key], getattr(card, key)
        if (old or "").strip() != (new or "").strip():
            record(card, key, actor, **{"from": old, "to": new})
    if (before["body"] or "").strip() != (card.body or "").strip():
        record(card, "body", actor)
    for key in ("labels", "assignees"):
        old, new = before[key], getattr(card, key)
        added = [v for v in new if v not in old]
        removed = [v for v in old if v not in new]
        if added or removed:
            record(card, key, actor, added=added, removed=removed)
    if card.status and card.status != before["status"]:
        _record_status(card, actor)


def _record_status(card: Card, actor: str | None) -> None:
    from .. import assignments

    failed = card.status == "failed"
    # A bot's run already leaves its own comment when it ends (bot_runs); repeat it only to
    # say WHO stopped the run.
    stopped_by_someone = failed and card.error == "cancelled" and (actor or "agent") != "agent"
    if card.status != "running" and assignments.bot_refs(card.assignees) and not stopped_by_someone:
        return
    record(card, "status", actor, to=card.status,
           error=card.error if failed else None, retries=card.retries if failed else None)


def record(card: Card, type_: str, actor: str | None, **data: Any) -> None:
    author, by = (actor or "").strip() or "agent", None
    if author.startswith(_AGENT_FOR):
        author, by = "agent", author[len(_AGENT_FOR):]
    event: dict[str, Any] = {"type": type_}
    event.update({k: _clip(v) for k, v in data.items() if v})
    if by:
        event["by"] = by
    now = datetime.now(timezone.utc)
    last = card.comments[-1] if card.comments else None
    if type_ == "body" and last and last.event == event and last.author == author \
            and _within(last.at, now, BODY_MERGE_WINDOW):
        last.at = now.strftime(_TIME)
        return
    card.comments.append(Comment(id=uuid.uuid4().hex[:12], author=author, at=now.strftime(_TIME),
                                 text=_describe(event), event=event))
    _trim(card)


def _clip(value: Any) -> Any:
    if isinstance(value, str) and len(value) > _MAX_VALUE_CHARS:
        return value[:_MAX_VALUE_CHARS] + "…"
    return value


def _within(at: str, now: datetime, window: timedelta) -> bool:
    try:
        then = datetime.strptime(at, _TIME).replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return now - then <= window


def _trim(card: Card) -> None:
    """Drop the oldest events over the cap; what people wrote is never dropped."""
    extra = sum(1 for c in card.comments if c.event) - MAX_EVENTS
    if extra <= 0:
        return
    kept: list[Comment] = []
    for c in card.comments:
        if c.event and extra > 0:
            extra -= 1
            continue
        kept.append(c)
    card.comments = kept


def _describe(e: dict[str, Any]) -> str:
    kind, old, new = e["type"], e.get("from") or "—", e.get("to") or "—"
    if kind == "created":
        return f"Criou o card em {new}"
    if kind == "moved":
        tail = " e concluiu" if e.get("completed") else " e reabriu" if e.get("reopened") else ""
        return f"Moveu de {old} para {new}{tail}"
    if kind == "body":
        return "Editou a descrição"
    if kind == "completed":
        return "Concluiu o card"
    if kind == "reopened":
        return "Reabriu o card"
    if kind == "status":
        if new == "running":
            return "Execução iniciada"
        if new == "done":
            return "Execução concluída"
        why = f" ({_ERROR.get(e['error'], e['error'])})" if e.get("error") else ""
        tries = f", novas tentativas: {e['retries']}" if e.get("retries") else ""
        return f"Execução falhou{why}{tries}"
    if kind in ("labels", "assignees"):
        parts = [f"+ {', '.join(e['added'])}"] if e.get("added") else []
        if e.get("removed"):
            parts.append(f"− {', '.join(e['removed'])}")
        return f"{'Etiquetas' if kind == 'labels' else 'Responsáveis'}: {'; '.join(parts)}"
    if kind == "priority":
        old, new = _PRIORITY.get(old, old), _PRIORITY.get(new, new)
    label = {"title": "Título", "due": "Prazo", "priority": "Prioridade"}[kind]
    return f"{label}: {old} → {new}"


def without_events(data: dict[str, Any]) -> dict[str, Any]:
    """Replace the events of a card/lane/board dict (in place) with a ``history_count``.

    For readers that pay per token: they still see what people wrote.
    """
    for lane in data.get("lanes", []):
        without_events(lane)
    for card in data.get("cards", []):
        without_events(card)
    comments = data.get("comments")
    if comments:
        kept = [c for c in comments if not c.get("event")]
        if len(kept) < len(comments):
            data["history_count"] = len(comments) - len(kept)
        if kept:
            data["comments"] = kept
        else:
            del data["comments"]
    return data
