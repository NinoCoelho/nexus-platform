# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Card CRUD operations on vault kanban boards."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from .. import assignments
from .. import shared_mounts as _shared
from . import history
from .boards import read_board, write_board
from .models import CARD_ERRORS, CARD_PRIORITIES, CARD_STATUSES, Board, Card, Comment, Lane


def _find_card(board: Board, card_id: str) -> tuple[Lane, Card, int] | None:
    for lane in board.lanes:
        for idx, card in enumerate(lane.cards):
            if card.id == card_id:
                return lane, card, idx
    return None


def _find_lane(board: Board, lane_id: str) -> Lane | None:
    for lane in board.lanes:
        if lane.id == lane_id:
            return lane
    return None


def _coerce_str_list(raw: Any) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return [str(s).strip() for s in raw if str(s).strip()]
    if isinstance(raw, str):
        return [s.strip() for s in raw.split(",") if s.strip()]
    return []


def _apply_updates(path: str, card: Card, updates: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Set the fields on ``card`` (validating everything) and return the newly assigned
    ``(people, bots)``. Nothing is written or notified here."""
    if "title" in updates:
        card.title = str(updates["title"])
    if "body" in updates:
        card.body = str(updates["body"])
    if "session_id" in updates:
        sid = updates["session_id"]
        card.session_id = str(sid) if sid else None
    if "status" in updates:
        raw = updates["status"]
        if raw is None or raw == "":
            card.status = None
        elif raw in CARD_STATUSES:
            card.status = raw
        else:
            raise ValueError(f"invalid status {raw!r}; allowed: {sorted(CARD_STATUSES)}")
    if "retries" in updates:
        card.retries = max(0, int(updates["retries"] or 0))
    if "error" in updates:
        raw = updates["error"]
        if not raw:
            card.error = None
        elif raw in CARD_ERRORS:
            card.error = raw
        else:
            raise ValueError(f"invalid error {raw!r}; allowed: {sorted(CARD_ERRORS)}")
    if "due" in updates:
        raw = updates["due"]
        card.due = str(raw).strip() if raw else None
    if "priority" in updates:
        raw = updates["priority"]
        if raw is None or raw == "":
            card.priority = None
        elif raw in CARD_PRIORITIES:
            card.priority = raw
        else:
            raise ValueError(f"invalid priority {raw!r}; allowed: {sorted(CARD_PRIORITIES)}")
    if "labels" in updates:
        raw = updates["labels"]
        card.labels = _coerce_str_list(raw)
    added: list[str] = []
    added_bots: list[str] = []
    if "assignees" in updates:
        raw = updates["assignees"]
        before = list(card.assignees)
        card.assignees = _coerce_str_list(raw)
        added = assignments.new_refs(card.assignees, before)
        added_bots = assignments.new_bot_refs(card.assignees, before)
        assignments.check_bots(added_bots)
        assignments.check("kanban_card", path, card.id, card.title, added,
                          grant=bool(updates.get("grant_access")))
    return added, added_bots


@_shared.locked
def add_card(
    path: str,
    lane_id: str,
    title: str,
    body: str = "",
    *,
    fields: dict[str, Any] | None = None,
    actor: str | None = None,
) -> Card:
    """Create a card. ``fields``: initial due/priority/labels/assignees (as in ``update_card``).
    ``actor`` is who the history names; default ``agent``."""
    import platform_core.vault_kanban.hooks as _hooks_mod

    board = read_board(path)
    lane = _find_lane(board, lane_id)
    if lane is None:
        raise KeyError(f"lane {lane_id!r} not found")
    card = Card(id=str(uuid.uuid4()), title=title, body=body)
    added, added_bots = _apply_updates(path, card, fields or {})
    history.record(card, "created", actor, to=lane.title)
    lane.cards.append(card)
    write_board(path, board)
    assignments.notify("kanban_card", path, card.id, card.title, added, due=card.due)

    # Fire the lane-change hook for "card lands in this lane" symmetry: a
    # new card created directly in a prompt-bearing lane should run the
    # prompt, just like a move into that lane does. ``src_lane_id`` is empty
    # to flag a fresh card with no source lane.
    hook = _hooks_mod._lane_change_hook
    if hook is not None:
        try:
            hook(
                path=path,
                card_id=card.id,
                src_lane_id="",
                dst_lane_id=lane.id,
                dst_lane_prompt=lane.prompt,
            )
        except Exception:
            import logging
            logging.getLogger(__name__).exception("lane_change_hook raised on add_card")
    _hooks_mod.notify_card_event(
        "created", board=path, card_id=card.id, title=card.title,
        lane_id=lane.id, lane_title=lane.title, status=card.status,
    )
    _fire_bot_assign(path, card.id, added_bots)
    return card


@_shared.locked
def update_card(
    path: str,
    card_id: str,
    updates: dict[str, Any],
    *,
    actor: str | None = None,
) -> Card:
    board = read_board(path)
    found = _find_card(board, card_id)
    if found is None:
        raise KeyError(f"card {card_id!r} not found")
    lane, card, _ = found
    old_status = card.status
    before = history.snapshot(card)
    added, added_bots = _apply_updates(path, card, updates)
    history.record_changes(card, before, actor)
    write_board(path, board)
    assignments.notify("kanban_card", path, card.id, card.title, added, due=card.due,
                         grant=bool(updates.get("grant_access")))
    _fire_bot_assign(path, card.id, added_bots)
    if card.status != old_status and card.status in ("failed", "done"):
        import platform_core.vault_kanban.hooks as _hooks_mod

        _hooks_mod.notify_card_event(
            card.status, board=path, card_id=card.id, title=card.title,
            lane_id=lane.id, lane_title=lane.title, status=card.status, error=card.error,
        )
    return card


def _fire_bot_assign(path: str, card_id: str, handles: list[str]) -> None:
    """Tell the server a bot was just assigned; it runs the card. Never breaks the write."""
    if not handles:
        return
    import logging

    import platform_core.vault_kanban.hooks as _hooks_mod

    hook = _hooks_mod._bot_assign_hook
    if hook is None:
        return
    for handle in handles:
        try:
            hook(path=path, card_id=card_id, bot=handle)
        except Exception:
            logging.getLogger(__name__).exception("bot_assign_hook raised for @%s", handle)


COMMENT_MAX_CHARS = 4000


@_shared.locked
def add_comment(path: str, card_id: str, text: str, author: str) -> Comment:
    """Append a comment to the card's history. ``author``: e-mail, ``bot:<handle>`` or ``agent``."""
    text = (text or "").strip()
    if not text:
        raise ValueError("comentário vazio")
    if len(text) > COMMENT_MAX_CHARS:
        raise ValueError(f"comentário muito longo (máx. {COMMENT_MAX_CHARS} caracteres)")
    board = read_board(path)
    found = _find_card(board, card_id)
    if found is None:
        raise KeyError(f"card {card_id!r} not found")
    _, card, _ = found
    comment = Comment(
        id=uuid.uuid4().hex[:12], author=(author or "agent").strip() or "agent",
        at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), text=text,
    )
    card.comments.append(comment)
    write_board(path, board)
    assignments.notify_comment("kanban_card", path, card.id, card.title, text, author=comment.author,
                               assignees=card.assignees, authors=[c.author for c in card.comments if not c.event])
    return comment


@_shared.locked
def delete_comment(path: str, card_id: str, comment_id: str, *, by: str | None = None,
                   is_manager: bool = False) -> None:
    """Remove a comment. Only its author (``by``) or a manager may; ``by=None`` skips the check
    (trusted internal callers)."""
    board = read_board(path)
    found = _find_card(board, card_id)
    if found is None:
        raise KeyError(f"card {card_id!r} not found")
    _, card, _ = found
    for i, c in enumerate(card.comments):
        if c.id == comment_id:
            if c.event:
                raise PermissionError("o histórico do card não pode ser apagado")
            if by is not None and not is_manager and c.author.lower() != by.strip().lower():
                raise PermissionError("só o autor ou um gerente pode apagar este comentário")
            card.comments.pop(i)
            write_board(path, board)
            return
    raise KeyError(f"comment {comment_id!r} not found")


@_shared.locked
def move_card(
    path: str,
    card_id: str,
    lane_id: str,
    position: int | None = None,
    by: str | None = None,
    *,
    actor: str | None = None,
) -> Card:
    """``by`` is the person credited with a completion; ``actor`` (default ``by``) is who the
    history names, e.g. the agent acting for that person."""
    import platform_core.vault_kanban.hooks as _hooks_mod

    board = read_board(path)
    found = _find_card(board, card_id)
    if found is None:
        raise KeyError(f"card {card_id!r} not found")
    src_lane, card, src_idx = found
    dst_lane = _find_lane(board, lane_id)
    if dst_lane is None:
        raise KeyError(f"lane {lane_id!r} not found")
    src_lane.cards.pop(src_idx)
    if position is None or position >= len(dst_lane.cards):
        dst_lane.cards.append(card)
    else:
        dst_lane.cards.insert(max(0, position), card)
    # Entering / leaving a ``done`` lane completes / reopens the card.
    completion: str | None = None
    if src_lane.id != dst_lane.id:
        if dst_lane.done and not card.completed:
            _mark_completed(card, by)
            completion = "completed"
        elif not dst_lane.done and card.completed:
            _clear_completed(card)
            completion = "reopened"
        history.record(card, "moved", actor or by, **{"from": src_lane.title, "to": dst_lane.title},
                       completed=completion == "completed", reopened=completion == "reopened")
    write_board(path, board)

    # Fire the lane-change hook *after* persisting. Cross-lane only — staying
    # within the same lane is just a reorder, never an auto-dispatch trigger.
    hook = _hooks_mod._lane_change_hook
    if hook is not None and src_lane.id != dst_lane.id:
        try:
            hook(
                path=path,
                card_id=card.id,
                src_lane_id=src_lane.id,
                dst_lane_id=dst_lane.id,
                dst_lane_prompt=dst_lane.prompt,
            )
        except Exception:
            # Never let a misbehaving hook break a successful move.
            import logging
            logging.getLogger(__name__).exception("lane_change_hook raised")
    if src_lane.id != dst_lane.id:
        _hooks_mod.notify_card_event(
            "moved", board=path, card_id=card.id, title=card.title,
            lane_id=dst_lane.id, lane_title=dst_lane.title,
            from_lane_id=src_lane.id, status=card.status,
        )
    if completion:
        _notify_completion(completion, path, card, dst_lane, by)
    return card


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mark_completed(card: Card, by: str | None) -> None:
    card.completed_at = _now_iso()
    card.completed_by = (by or "").strip() or None
    card.checked = True


def _clear_completed(card: Card) -> None:
    card.completed_at = None
    card.completed_by = None
    card.checked = False


def _notify_completion(event: str, path: str, card: Card, lane: Lane, by: str | None) -> None:
    import platform_core.vault_kanban.hooks as _hooks_mod

    _hooks_mod.notify_card_event(
        event, board=path, card_id=card.id, title=card.title,
        lane_id=lane.id, lane_title=lane.title, status=card.status,
        by=by, assignees=list(card.assignees), due=card.due,
    )
    if event == "completed":
        assignments.notify_completion("kanban_card", path, card.id, card.title,
                                      card.assignees, by=by, due=card.due)


@_shared.locked
def complete_card(path: str, card_id: str, by: str | None = None, *,
                  actor: str | None = None) -> Card:
    """Mark a card completed. Moves it to the first ``done`` lane when the board has one."""
    board = read_board(path)
    found = _find_card(board, card_id)
    if found is None:
        raise KeyError(f"card {card_id!r} not found")
    lane, card, _ = found
    if card.completed:
        return card
    target = next((ln for ln in board.lanes if ln.done), None)
    if target is not None and target.id != lane.id:
        return move_card(path, card_id, target.id, None, by, actor=actor)
    _mark_completed(card, by)
    history.record(card, "completed", actor or by)
    write_board(path, board)
    _notify_completion("completed", path, card, lane, by)
    return card


@_shared.locked
def reopen_card(path: str, card_id: str, by: str | None = None, *,
                actor: str | None = None) -> Card:
    """Clear completion. A card sitting in a ``done`` lane goes back to the first non-done lane."""
    board = read_board(path)
    found = _find_card(board, card_id)
    if found is None:
        raise KeyError(f"card {card_id!r} not found")
    lane, card, _ = found
    if not card.completed and not lane.done:
        return card
    target = next((ln for ln in board.lanes if not ln.done), None) if lane.done else None
    if target is not None:
        return move_card(path, card_id, target.id, None, by, actor=actor)
    _clear_completed(card)
    history.record(card, "reopened", actor or by)
    write_board(path, board)
    _notify_completion("reopened", path, card, lane, by)
    return card


@_shared.locked
def delete_card(path: str, card_id: str) -> None:
    board = read_board(path)
    found = _find_card(board, card_id)
    if found is None:
        raise KeyError(f"card {card_id!r} not found")
    lane, _, idx = found
    lane.cards.pop(idx)
    write_board(path, board)
