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


def _call(kind: str, path: str, item_id: str, title: str, refs: list[str], *, dry_run: bool,
          due: str | None = None, grant: bool = False) -> dict[str, Any]:
    assert _hook is not None
    return _hook({"kind": kind, "path": path, "item_id": item_id, "title": title,
                  "assignees": refs, "dry_run": dry_run, "due": due, "grant": grant})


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
