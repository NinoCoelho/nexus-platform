# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Routes for vault kanban board operations: /vault/kanban*."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

log = logging.getLogger(__name__)

router = APIRouter()

# Kanban lives inside the vault as a plain .md file with
# `kanban-plugin: basic` frontmatter (Obsidian-compatible).


@router.get("/vault/kanban")
async def vault_kanban_get(path: str) -> dict:
    from ... import vault_kanban
    try:
        board = vault_kanban.read_board(path)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="file not found")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {"path": path, **board.to_dict()}


@router.post("/vault/kanban", status_code=status.HTTP_201_CREATED)
async def vault_kanban_create(body: dict) -> dict:
    """Scaffold a new kanban .md file. Body: {path, title?, columns?}."""
    from ... import vault_kanban
    path = body.get("path", "")
    if not path:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="`path` required")
    try:
        board = vault_kanban.create_empty(
            path,
            title=body.get("title"),
            columns=body.get("columns"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {"path": path, **board.to_dict()}


@router.patch("/vault/kanban")
async def vault_kanban_patch_board(body: dict, path: str) -> dict:
    """Update board-level fields. Body: {title?, board_prompt?,
    card_max_retries?, card_max_iterations?} (the last two are overrides;
    null clears them)."""
    from ... import vault_kanban
    updates: dict[str, Any] = {}
    if "title" in body:
        updates["title"] = body["title"]
    if "board_prompt" in body:
        updates["board_prompt"] = body["board_prompt"] or None
    for key in ("card_max_retries", "card_max_iterations"):
        if key in body:
            try:
                updates[key] = None if body[key] in (None, "") else int(body[key])
            except (TypeError, ValueError):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"{key} must be an integer",
                )
    if not updates:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="no fields to update")
    try:
        board = vault_kanban.update_board(path, updates)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="file not found")
    return {"path": path, **board.to_dict()}


@router.patch("/vault/kanban/cards/{card_id}")
async def vault_kanban_patch_card(card_id: str, body: dict, path: str) -> dict:
    """Update title/body or move between lanes. Body: {title?, body?, lane?, position?}."""
    from ... import vault_kanban
    try:
        if "lane" in body:
            card = vault_kanban.move_card(
                path, card_id, body["lane"], body.get("position"), by=_comment_author(),
            )
            # Also apply any content edits in the same call.
            updates = {k: body[k] for k in ("title", "body", "session_id", "status", "due", "priority", "labels", "assignees") if k in body}
            if updates:
                card = vault_kanban.update_card(path, card_id, updates, actor=_comment_author())
        else:
            updates = {k: body[k] for k in ("title", "body", "session_id", "status", "due", "priority", "labels", "assignees") if k in body}
            card = vault_kanban.update_card(path, card_id, updates, actor=_comment_author())
        if isinstance(body.get("completed"), bool):
            if body["completed"]:
                card = vault_kanban.complete_card(path, card_id, _comment_author())
            else:
                card = vault_kanban.reopen_card(path, card_id, _comment_author())
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:  # includes AssignmentError (unknown user/bot, no access)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return card.to_dict()


@router.post("/vault/kanban/cards/{card_id}/complete")
async def vault_kanban_complete_card(card_id: str, path: str) -> dict:
    """Mark a card completed (moves it to the board's first ``done`` lane, if any)."""
    from ... import vault_kanban
    try:
        card = vault_kanban.complete_card(path, card_id, _comment_author())
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return card.to_dict()


@router.post("/vault/kanban/cards/{card_id}/reopen")
async def vault_kanban_reopen_card(card_id: str, path: str) -> dict:
    """Clear a card's completion (a card in a ``done`` lane goes back to the first other lane)."""
    from ... import vault_kanban
    try:
        card = vault_kanban.reopen_card(path, card_id, _comment_author())
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return card.to_dict()


@router.post("/vault/kanban/cards", status_code=status.HTTP_201_CREATED)
async def vault_kanban_add_card(body: dict, path: str) -> dict:
    """Create a card. Body: {lane, title, body?, due?, priority?, labels?, assignees?}."""
    from ... import vault_kanban
    lane = body.get("lane", "")
    title = body.get("title", "")
    if not lane or not title:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="`lane` and `title` required")
    try:
        card = vault_kanban.add_card(
            path, lane, title, body.get("body", ""), actor=_comment_author(),
            fields={k: body[k] for k in ("due", "priority", "labels", "assignees") if k in body},
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:  # includes AssignmentError
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return card.to_dict()


def _comment_author() -> str:
    import os

    return os.environ.get("NEXUS_USER_EMAIL", "").strip().lower() or "user"


@router.post("/vault/kanban/cards/{card_id}/comments", status_code=status.HTTP_201_CREATED)
async def vault_kanban_add_comment(card_id: str, body: dict, path: str) -> dict:
    """Append a comment to the card's history. Body: ``{text}``."""
    from ... import vault_kanban
    try:
        c = vault_kanban.add_comment(path, card_id, str(body.get("text") or ""), _comment_author())
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return c.to_dict()


@router.delete("/vault/kanban/cards/{card_id}/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def vault_kanban_delete_comment(card_id: str, comment_id: str, path: str) -> None:
    from ... import vault_kanban
    try:
        vault_kanban.delete_comment(path, card_id, comment_id, by=_comment_author())
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))


@router.delete("/vault/kanban/cards/{card_id}", status_code=status.HTTP_204_NO_CONTENT)
async def vault_kanban_delete_card(card_id: str, path: str) -> None:
    from ... import vault_kanban
    try:
        vault_kanban.delete_card(path, card_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.get("/vault/kanban/boards")
async def vault_kanban_boards() -> dict:
    """List every kanban board in the vault as ``[{path, title, stats}]``."""
    from ... import vault_kanban
    boards = vault_kanban.list_boards()
    return {"boards": boards, "count": len(boards)}


@router.post("/vault/kanban/query")
async def vault_kanban_query(body: dict) -> dict:
    """Cross-board card search. Body keys (all optional):
    text, label, assignee, priority, status, due_before, due_after, lane, completed (bool), completed_after (ISO UTC), limit.
    """
    from ... import vault_kanban
    kwargs = {
        k: body[k]
        for k in (
            "text", "label", "assignee", "priority", "status",
            "due_before", "due_after", "lane", "completed_after",
        )
        if k in body and body[k] not in (None, "")
    }
    if isinstance(body.get("completed"), bool):
        kwargs["completed"] = body["completed"]
    limit = int(body.get("limit") or 100)
    hits = vault_kanban.query_boards(limit=limit, **kwargs)
    return {"hits": hits, "count": len(hits)}


@router.post("/vault/kanban/lanes", status_code=status.HTTP_201_CREATED)
async def vault_kanban_add_lane(body: dict, path: str) -> dict:
    from ... import vault_kanban
    title = body.get("title", "")
    if not title:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="`title` required")
    lane = vault_kanban.add_lane(path, title)
    return lane.to_dict()


@router.patch("/vault/kanban/lanes/{lane_id}")
async def vault_kanban_patch_lane(lane_id: str, body: dict, path: str) -> dict:
    """Update a lane's title/prompt/model and/or reorder it within the board.

    Body: ``{title?, prompt?, model?, bot?, wip_limit?, color?, position?}``. Including ``position``
    moves the lane to that zero-based index; metadata edits in the same call
    are applied afterwards (mirrors how move_card folds in updates).
    """
    from ... import vault_kanban
    try:
        if "position" in body:
            lane = vault_kanban.move_lane(path, lane_id, body.get("position"))
            updates = {k: body[k] for k in ("title", "prompt", "model", "bot", "wip_limit", "color", "done") if k in body}
            if updates:
                lane = vault_kanban.update_lane(path, lane_id, updates)
        else:
            lane = vault_kanban.update_lane(path, lane_id, body)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return lane.to_dict()


@router.delete("/vault/kanban/lanes/{lane_id}", status_code=status.HTTP_204_NO_CONTENT)
async def vault_kanban_delete_lane(lane_id: str, path: str) -> None:
    from ... import vault_kanban
    vault_kanban.delete_lane(path, lane_id)


@router.post("/vault/kanban/cards/{card_id}/cancel")
async def vault_kanban_cancel_card(card_id: str, path: str) -> dict:
    from ..kanban_queue import get_queue
    cancelled = get_queue().cancel(path, card_id, actor=_comment_author())
    if not cancelled:
        from ... import vault_kanban
        from ...vault_kanban.cards import _find_card
        try:
            board = vault_kanban.read_board(path)
        except FileNotFoundError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="file not found")
        found = _find_card(board, card_id)
        if found is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="card not found")
        if found[1].status != "running":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="card is not running or queued",
            )
        try:
            vault_kanban.update_card(
                path, card_id, {"status": "failed", "error": "cancelled"},
                actor=_comment_author(),
            )
        except Exception:
            log.exception("cancel: status update failed for card %s", card_id)
    return {"ok": True, "card_id": card_id}


@router.post("/vault/kanban/cards/{card_id}/retry")
async def vault_kanban_retry_card(
    card_id: str,
    path: str,
    request: Request,
    mode: str = "restart",
) -> dict:
    """Manual retry. ``mode=continue`` resumes the card's session with a
    "continue" message (fresh retry budget); ``mode=restart`` re-dispatches
    the card from its seed (the historical behaviour)."""
    from ..deps import get_agent, get_sessions
    if mode not in ("continue", "restart"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="mode must be 'continue' or 'restart'",
        )
    a = get_agent(request)
    store = get_sessions(request)
    try:
        if mode == "continue":
            from .vault_dispatch_helpers import continue_card
            return await continue_card(path=path, card_id=card_id, a=a, store=store)
        from .vault_dispatch import _dispatch_impl
        return await _dispatch_impl(
            path=path, card_id=card_id, mode="background", a=a, store=store,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
