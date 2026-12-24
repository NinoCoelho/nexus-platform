# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Assigning kanban cards and calendar events to OTHER users.

An assignee that contains ``@`` is a user reference (e-mail); anything else stays the
free-text label it always was. The worker installs a hook (a call to the gateway, which
owns users, grants and the inbox). Two phases keep the vault honest:

* :func:`check` runs BEFORE the write and raises :class:`AssignmentError` when an assignee
  cannot interact with the item (unknown user, item not in a shared folder, no access).
* :func:`notify` runs AFTER the write and puts the item in the assignee's inbox.

Without a hook (tests, CLI) both are no-ops.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from typing import Any

log = logging.getLogger(__name__)

Hook = Callable[[dict[str, Any]], dict[str, Any]]
_hook: Hook | None = None


class AssignmentError(ValueError):
    """An assignee cannot be given this item; the message says why and what to do."""


def set_hook(fn: Hook | None) -> None:
    global _hook
    _hook = fn


def user_refs(assignees: Iterable[str] | None) -> list[str]:
    return sorted({a.strip().lower() for a in (assignees or []) if "@" in a})


def new_refs(after: Iterable[str] | None, before: Iterable[str] | None = ()) -> list[str]:
    return [r for r in user_refs(after) if r not in set(user_refs(before))]


BOT_PREFIX = "bot:"


def bot_refs(assignees: Iterable[str] | None) -> list[str]:
    """Handles (lower-case, no ``@``) of the ``bot:<handle>`` entries, sorted and unique."""
    out = {a.strip()[len(BOT_PREFIX):].strip().lstrip("@").lower()
           for a in (assignees or []) if a.strip().lower().startswith(BOT_PREFIX)}
    return sorted(h for h in out if h)


def new_bot_refs(after: Iterable[str] | None, before: Iterable[str] | None = ()) -> list[str]:
    prev = set(bot_refs(before))
    return [h for h in bot_refs(after) if h not in prev]


def bot_exists(handle: str) -> bool:
    """True when a bot with this @handle exists in this worker (same source as ``GET /bots``)."""
    from .home import sessions_db
    from .server.project_store import ProjectStore

    return ProjectStore(sessions_db()).get_by_handle(handle) is not None


def check_bots(handles: list[str]) -> None:
    """Raise :class:`AssignmentError` when a bot handle is unknown (runs BEFORE the write)."""
    for h in handles:
        if not bot_exists(h):
            raise AssignmentError(f"bot @{h} não existe; escolha um bot da lista")


def _call(kind: str, path: str, item_id: str, title: str, refs: list[str], *, dry_run: bool,
          due: str | None = None, grant: bool = False, event: str = "assigned") -> dict[str, Any]:
    assert _hook is not None
    return _hook({"kind": kind, "path": path, "item_id": item_id, "title": title,
                  "assignees": refs, "dry_run": dry_run, "due": due, "grant": grant,
                  "event": event})


def check(kind: str, path: str, item_id: str, title: str, refs: list[str], *, grant: bool = False) -> None:
    if not refs or _hook is None:
        return
    try:
        res = _call(kind, path, item_id, title, refs, dry_run=True, grant=grant)
    except Exception as exc:  # gateway unreachable: do not silently assign to someone unverified
        raise AssignmentError(f"could not verify the assignees right now ({type(exc).__name__}); try again") from exc
    problems = [p for p in res.get("results", []) if p.get("status") not in ("ok", "self")]
    if problems:
        raise AssignmentError("; ".join(p.get("message") or f"{p.get('email')}: {p.get('status')}" for p in problems))


def notify(kind: str, path: str, item_id: str, title: str, refs: list[str], *, due: str | None = None,
           grant: bool = False) -> None:
    if not refs or _hook is None:
        return
    try:
        _call(kind, path, item_id, title, refs, dry_run=False, due=due, grant=grant)
    except Exception:  # noqa: BLE001 — a failed notification must never break the write
        log.warning("assignments: notify failed (%s %s)", kind, item_id, exc_info=True)


def notify_completion(kind: str, path: str, item_id: str, title: str,
                      assignees: Iterable[str] | None, *, by: str | None = None,
                      due: str | None = None) -> None:
    """Tell the OTHER user-assignees that ``by`` completed the item (best-effort).

    Free-text and bot assignees are ignored; the completer is excluded. The gateway does
    not know who assigned the item (it is not recorded), so co-assignees are the audience.
    """
    me = (by or "").strip().lower()
    refs = [r for r in user_refs(assignees) if r.lower() != me]
    if not refs or _hook is None:
        return
    try:
        _call(kind, path, item_id, title, refs, dry_run=False, due=due, event="completed")
    except Exception:  # noqa: BLE001 — never break the write over a notification
        log.warning("assignments: completion notify failed (%s %s)", kind, item_id, exc_info=True)


_MENTION = re.compile(r"(?<![\w.])@([\w.+-]+@[\w-]+(?:\.[\w-]+)+)")


def mentioned(text: str) -> list[str]:
    """E-mails written as ``@name@company.com``."""
    return sorted({m.rstrip(".").lower() for m in _MENTION.findall(text or "")})


def notify_comment(kind: str, path: str, item_id: str, title: str, text: str, *, author: str,
                   assignees: Iterable[str] | None, authors: Iterable[str] | None) -> None:
    """Tell the assignees, earlier commenters and mentioned people (best-effort)."""
    refs = user_refs([*(assignees or []), *(authors or []), *mentioned(text)])
    me = (author or "").strip().lower()
    named = set(mentioned(text))
    # The gateway takes 20: mentioned people go first.
    refs = sorted((r for r in refs if r != me), key=lambda r: r not in named)[:20]
    if not refs or _hook is None:
        return
    try:
        _hook({"kind": kind, "path": path, "item_id": item_id, "title": title, "assignees": refs,
               "dry_run": False, "event": "comment", "body": text, "author": author})
    except Exception:  # noqa: BLE001 — never break the write over a notification
        log.warning("assignments: comment notify failed (%s %s)", kind, item_id, exc_info=True)
