# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Retry-with: re-runs the session's last turn with a reasoning/routing override.

``POST /chat/{session_id}/retry-with`` reuses the existing rollback
(``DELETE /sessions/{id}/messages/last``) to remove the last exchange from the history
and delegates the new turn to ``/chat/stream``, then returns the same SSE.

Link to the original: the store keeps no per-turn metadata (it would require a
schema migration), so ``retry_of`` is echoed in the ``X-Nexus-Retry-Of`` header
and in the first SSE frame (``event: retry_of``), with no persistence.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ...agent.llm import Role
from ...agent.loop import Agent
from ...i18n import t
from ..deps import get_agent, get_job_tracker, get_locale, get_sessions
from ..schemas import Attachment, ChatRequest
from ..session_store import SessionStore

log = logging.getLogger(__name__)

router = APIRouter()

# Reasoning ladder; "auto" and unknown have no position (they step up to "high").
_LADDER = ("off", "low", "medium", "high", "max")

# Last effective reasoning requested per session (in memory, bounded): only used
# to resolve "higher". After a restart it is unknown and "higher" becomes "high".
_LAST_REASONING: dict[str, str] = {}
_LAST_REASONING_CAP = 512


def remember_reasoning(session_id: str, level: str | None) -> None:
    """Records the turn's effective reasoning (called by /chat/stream)."""
    if not level:
        return
    _LAST_REASONING.pop(session_id, None)
    _LAST_REASONING[session_id] = level
    while len(_LAST_REASONING) > _LAST_REASONING_CAP:
        _LAST_REASONING.pop(next(iter(_LAST_REASONING)))


def next_reasoning(last: str | None) -> str:
    """Next level above ``last``; unknown -> high; max stays max."""
    if last not in _LADDER:
        return "high"
    return _LADDER[min(_LADDER.index(last) + 1, len(_LADDER) - 1)]


class RetryWithRequest(BaseModel):
    reasoning: Literal["auto", "off", "low", "medium", "high", "max", "higher"] | None = None
    routing: Literal["economy", "balanced", "performance", "local", "automatic"] | None = None
    # The store has no turn ids: accepted for compatibility and ignored (always the last).
    turn_id: str | None = None


def _conflict(reason: str, session_id: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"reason": reason, "session_id": session_id, "message": message},
    )


@router.post("/chat/{session_id}/retry-with")
async def retry_with(
    session_id: str,
    body: RetryWithRequest,
    request: Request,
    a: Agent = Depends(get_agent),
    store: SessionStore = Depends(get_sessions),
    tracker=Depends(get_job_tracker),
    locale: str = Depends(get_locale),
) -> StreamingResponse:
    from ..services.chat_turn_runner import get_running_turn, is_clearing
    from .chat_stream import chat_stream_route
    from .sessions import rollback_last_message

    session = await asyncio.to_thread(store.get, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=t("errors.sessions.not_found", locale))

    # All refusals come BEFORE the rollback: never lose the message to a late 409.
    if is_clearing(session_id):
        raise _conflict("session_clearing", session_id, "the session context is being cleared")
    if get_running_turn(session_id) is not None:
        raise _conflict("turn_active", session_id, "a turn is still processing; wait for it to finish")
    if store.list_pending_for_session(session_id, kind="form"):
        raise _conflict("parked_form", session_id, "answer the parked form first")

    history = list(session.history)
    idx = next((i for i in range(len(history) - 1, -1, -1) if history[i].role == Role.USER), None)
    if idx is None:
        raise _conflict("nothing_to_retry", session_id, "no user message to retry")

    content = history[idx].content
    attachments: list[Attachment] = []
    if isinstance(content, list):
        text = " ".join(p.text for p in content if p.kind == "text" and p.text)
        attachments = [
            Attachment(vault_path=p.vault_path, mime_type=p.mime_type)
            for p in content
            if p.kind != "text" and p.vault_path
        ]
    else:
        text = content or ""

    reasoning = body.reasoning
    if reasoning == "higher":
        reasoning = next_reasoning(_LAST_REASONING.get(session_id))

    # Reuse of the existing rollback: removes the last exchange (trailing user + assistant/tool
    # messages) and journals it for history_recall.
    await rollback_last_message(session_id, store, locale)

    req = ChatRequest(
        session_id=session_id,
        message=text,
        attachments=attachments,
        model=f"strategy:{body.routing}" if body.routing else None,
        inference={"reasoning": reasoning} if reasoning else None,
        mode=store.get_mode(session_id),  # retry keeps the session's last mode
    )
    response = await chat_stream_route(req, request, a, store, tracker)

    retry_of = {"session_id": session_id, "seq": idx}
    inner = response.body_iterator

    async def _stream() -> AsyncIterator[str]:
        yield "event: retry_of\ndata: " + json.dumps(retry_of) + "\n\n"
        async for chunk in inner:
            yield chunk

    response.body_iterator = _stream()
    response.headers["X-Nexus-Retry-Of"] = str(idx)
    return response
