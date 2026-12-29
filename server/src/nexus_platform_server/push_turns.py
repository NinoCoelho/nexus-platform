# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Turn events from a user's worker → Live Activity updates and notifications.

A phone "watches" a session while it cares about the turn (the app registers the
watch). Only watched sessions get activity updates and a "finished" alert, so a
turn started on the web does not buzz the phone; a turn waiting for the human
alerts every device of the user.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .routes_devices import drop_watch, list_user_tokens, list_watches

router = APIRouter()

_DISMISS_AFTER_S = 15 * 60


class TurnEvent(BaseModel):
    kind: Literal["started", "tool", "needs_input", "resumed", "finished"]
    session_id: str = Field(min_length=1, max_length=200)
    bot_id: str = Field(default="", max_length=200)
    tool: str = Field(default="", max_length=80)
    outcome: Literal["ok", "error", "cancelled"] = "ok"


def _state(event: TurnEvent) -> dict[str, str]:
    """Must match ``TurnActivityAttributes.ContentState`` in the iOS app."""
    if event.kind == "finished":
        status = {"ok": "finished", "error": "failed", "cancelled": "cancelled"}[event.outcome]
    else:
        status = "needsInput" if event.kind == "needs_input" else "running"
    return {"status": status, "tool": event.tool}


async def dispatch(platform: Any, user_id: str, event: TurnEvent) -> int:
    """Returns how many pushes APNs accepted."""
    sender = getattr(platform, "push_sender", None)
    store = platform.store
    watches = list_watches(store, user_id, event.session_id)
    if event.kind == "finished":
        drop_watch(store, user_id, event.session_id)
    if sender is None or not sender.enabled:
        return 0

    sent = 0
    now = int(time.time())
    aps: dict[str, Any] = {
        "timestamp": now,
        "event": "end" if event.kind == "finished" else "update",
        "content-state": _state(event),
    }
    if event.kind == "finished":
        aps["dismissal-date"] = now + _DISMISS_AFTER_S
    for watch in watches:
        if watch["activity_token"]:
            sent += await sender.send_activity(
                watch["activity_token"], watch["environment"], aps=aps,
                priority=10 if event.kind in ("needs_input", "finished") else 5,
            )

    if event.kind == "needs_input":
        key = "push.input"
    elif event.kind == "finished" and event.outcome != "cancelled":
        key = "push.finished" if event.outcome == "ok" else "push.failed"
    else:
        return sent
    rows = list_user_tokens(store, user_id)
    if event.kind == "finished":
        watching = {w["server_ref"] for w in watches}
        rows = [r for r in rows if r["server_ref"] in watching]
    if rows:
        sent += await sender.send(
            rows, title="", body="",
            alert={"title-loc-key": f"{key}.title", "loc-key": f"{key}.body"},
            data={"kind": "turn", "session_id": event.session_id, "bot_id": event.bot_id},
        )
    return sent


@router.post("/internal/push/events")
async def internal_push_event(event: TurnEvent, request: Request) -> JSONResponse:
    """Called by the user's worker; the instance token names the user."""
    from .llm_proxy import _instance_handle

    handle, error = _instance_handle(request)  # also refuses inactive accounts
    if error is not None:
        return error
    sent = await dispatch(request.app.state.platform, handle.user_id, event)
    return JSONResponse({"ok": True, "sent": sent})
