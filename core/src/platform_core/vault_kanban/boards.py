# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""High-level board I/O and cross-board query."""

from __future__ import annotations

from datetime import date
from typing import Any

from .. import shared_mounts as _shared
from .. import vault
from .models import Board, Lane, is_kanban_file
from .parser import _slug, parse, serialize


def read_board(path: str) -> Board:
    file = vault.read_file(path)
    return parse(file["content"])


def write_board(path: str, board: Board) -> None:
    vault.write_file(path, serialize(board))


def create_empty(path: str, title: str | None = None, columns: list[str] | None = None) -> Board:
    """Scaffold a new kanban file at path with default lanes."""
    cols = columns or ["Todo", "Doing", "Done"]
    board = Board(
        title=title or path.rsplit("/", 1)[-1].removesuffix(".md").replace("-", " ").title() or "Kanban",
        frontmatter={"kanban-plugin": "basic"},
        lanes=[Lane(id=_slug(c), title=c) for c in cols],
    )
    write_board(path, board)
    return board


@_shared.locked
def update_board(path: str, updates: dict[str, Any]) -> Board:
    """Apply partial updates to a board's top-level fields and persist."""
    board = read_board(path)
    if "title" in updates and updates["title"]:
        board.title = updates["title"]
    if "board_prompt" in updates:
        board.board_prompt = updates["board_prompt"]
    # Per-board overrides of agent.card_max_retries / card_max_iterations,
    # kept in the frontmatter. ``None``/"" clears the override.
    for key in ("card_max_retries", "card_max_iterations"):
        if key in updates:
            raw = updates[key]
            if raw is None or raw == "":
                board.frontmatter.pop(key, None)
            else:
                board.frontmatter[key] = max(0, int(raw))
    write_board(path, board)
    return board


def _done_ids(board: Board) -> set[int]:
    """``id()`` of the cards that count as done: marked completed, or sitting in a lane flagged ``done``.
    Boards with no flagged lane fall back to the old heuristic (the last lane, when there is more than one)."""
    done_lanes = [ln for ln in board.lanes if ln.done]
    if not done_lanes and len(board.lanes) > 1:
        done_lanes = [board.lanes[-1]]
    done = {id(c) for ln in done_lanes for c in ln.cards}
    done |= {id(c) for ln in board.lanes for c in ln.cards if c.completed}
    return done


def _board_stats(board: Board) -> dict[str, Any]:
    """Cheap summary for the home cards: totals, per lane, running, failures, overdue ("done": ``_done_ids``)."""
    today = date.today().isoformat()
    cards = [c for lane in board.lanes for c in lane.cards]
    done_ids = _done_ids(board)
    return {
        "total": len(cards),
        "done": len(done_ids),
        "running": sum(1 for c in cards if c.status == "running"),
        "failed": sum(1 for c in cards if c.status == "failed"),
        "overdue": sum(1 for c in cards if c.due and c.due < today and id(c) not in done_ids),
        "lanes": [
            {"id": lane.id, "title": lane.title, "count": len(lane.cards),
             "color": lane.color, "done": lane.done}
            for lane in board.lanes
        ],
    }


def list_boards() -> list[dict[str, Any]]:
    """Return ``[{path, title, stats}]`` for every kanban board in the vault.

    Title resolution: parsed board title (frontmatter ``title`` → first H1 →
    parser default "Kanban") with a final fallback to the filename stem when
    the parser could not improve on the literal default. Sorted by lower-cased
    title for stable rendering.
    """
    out: list[dict[str, Any]] = []
    for entry in vault.list_tree():
        if entry.type != "file":
            continue
        path = entry.path
        if not path.endswith(".md"):
            continue
        try:
            file = vault.read_file(path)
        except (FileNotFoundError, OSError):
            continue
        if not is_kanban_file(file["content"]):
            continue
        try:
            board = parse(file["content"])
        except Exception:
            continue
        title = board.title
        if title == "Kanban":
            stem = path.rsplit("/", 1)[-1].removesuffix(".md")
            if stem:
                title = stem
        out.append({"path": path, "title": title, "stats": _board_stats(board)})
    out.sort(key=lambda b: b["title"].lower())
    return out


def query_boards(
    *,
    text: str | None = None,
    label: str | None = None,
    assignee: str | None = None,
    priority: str | None = None,
    status: str | None = None,
    due_before: str | None = None,
    due_after: str | None = None,
    lane: str | None = None,
    completed: bool | None = None,
    completed_after: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Search every kanban board in the vault for cards matching the criteria.

    Returns a flat list of hit dicts: ``{path, board_title, lane_id, lane_title,
    card_id, title, body, due, priority, labels, assignees, status, session_id}``.
    ``completed`` means done as the board counts it (``_done_ids``), so lists and totals agree.
    All filters are AND-combined; a missing filter matches everything. ``text``
    is case-insensitive substring match against title + body + labels.
    """
    text_q = text.lower().strip() if text else None
    hits: list[dict[str, Any]] = []
    for entry in vault.list_tree():
        if entry.type != "file":
            continue
        path = entry.path
        if not path.endswith(".md"):
            continue
        try:
            file = vault.read_file(path)
        except (FileNotFoundError, OSError):
            continue
        if not is_kanban_file(file["content"]):
            continue
        try:
            board = parse(file["content"])
        except Exception:
            continue
        done_ids = _done_ids(board)
        for ln in board.lanes:
            if lane and ln.id != lane and ln.title != lane:
                continue
            for card in ln.cards:
                if status and card.status != status:
                    continue
                if completed is not None and (id(card) in done_ids) != completed:
                    continue
                if completed_after and (not card.completed_at or card.completed_at < completed_after):
                    continue
                if priority and card.priority != priority:
                    continue
                if label and label not in card.labels:
                    continue
                if assignee and assignee not in card.assignees:
                    continue
                if due_before and (not card.due or card.due > due_before):
                    continue
                if due_after and (not card.due or card.due < due_after):
                    continue
                if text_q:
                    haystack = " ".join([
                        card.title or "",
                        card.body or "",
                        ",".join(card.labels),
                        ",".join(card.assignees),
                    ]).lower()
                    if text_q not in haystack:
                        continue
                hits.append({
                    "path": path,
                    "board_title": board.title,
                    "lane_id": ln.id,
                    "lane_title": ln.title,
                    "card_id": card.id,
                    "title": card.title,
                    "body": card.body,
                    "due": card.due,
                    "priority": card.priority,
                    "labels": list(card.labels),
                    "assignees": list(card.assignees),
                    "status": card.status,
                    "session_id": card.session_id,
                    "completed": card.completed,
                    "completed_at": card.completed_at,
                    "completed_by": card.completed_by,
                    "lane_done": ln.done,
                })
                if len(hits) >= limit:
                    return hits
    return hits
