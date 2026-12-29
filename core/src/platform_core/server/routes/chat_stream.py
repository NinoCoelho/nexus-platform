# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Streaming chat endpoint: POST /chat/stream.

The route only wires the request-side steps (``chat_stream_request``) to the
SSE generator (``chat_stream_turn``). Imports the shared in-flight tracking
dicts from chat.py so chat_cancel can cancel a stream task from chat.py's
endpoint.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ...agent.context import QUICK_CONTEXT
from ...agent.loop import Agent
from ..deps import get_agent, get_job_tracker, get_sessions
from ..job_tracker import JobTracker
from ..schemas import ChatRequest
from ..session_store import SessionStore
from .chat_stream_request import (
    SSE_HEADERS,
    guard_parked_form,
    mask_secrets,
    parse_resume_messages,
    resolve_model_id,
    resolve_surface,
    session_clearing_conflict,
    try_queue_on_active_turn,
)
from .chat_stream_turn import TurnCtx, make_job_publisher, turn_event_stream

router = APIRouter()


def ensure_quick_session(store, session, quick_context: str):
    """A stale id (a regular session, or one created before the quick chat existed)
    must never run as a full agent from the quick surface: start a fresh quick
    session instead; its id goes back to the client in the stream events."""
    if session.context == QUICK_CONTEXT:
        return session
    return store.get_or_create(None, context=quick_context, project_id=None)


@router.post("/chat/stream")
async def chat_stream_route(
    req: ChatRequest,
    request: Request,
    a: Agent = Depends(get_agent),
    store: SessionStore = Depends(get_sessions),
    tracker: JobTracker = Depends(get_job_tracker),
) -> StreamingResponse:
    mask_secrets(req, request)
    surface, surface_context = resolve_surface(req)
    quick_req = surface == "satellite-quick"
    session = store.get_or_create(
        req.session_id,
        context=(surface_context if quick_req else req.context or surface_context),
        project_id=None if quick_req else req.project_id,
    )
    # The quick chat is a property of the session (its context stamp, written at
    # creation): a request can't turn a regular bot session into one, nor leave it.
    if quick_req:
        session = ensure_quick_session(store, session, surface_context)
    quick = session.context == QUICK_CONTEXT
    if quick:
        surface = "satellite-quick"
    elif quick_req:
        surface = "satellite"

    # Stores the requested reasoning for the retry-with "higher".
    from .chat_retry import remember_reasoning

    remember_reasoning(session.id, req.reasoning)

    guard_parked_form(store, session.id)

    from ..services.chat_turn_runner import is_clearing as _is_clearing

    # clear-context in progress: refuse like an active turn (409), own reason.
    if _is_clearing(session.id):
        raise session_clearing_conflict(session.id)
    # Explicit request mode wins and is persisted; absent => the session's last mode.
    turn_mode = store.resolve_mode(session.id, req.mode)
    queued = try_queue_on_active_turn(req, store, session.id, surface, turn_mode)
    if queued is not None:
        return queued

    ctx = TurnCtx(
        req=req,
        agent=a,
        store=store,
        tracker=tracker,
        session=session,
        surface=surface,
        turn_mode=turn_mode,
        model_id=await resolve_model_id(req, store, session.project_id, quick=quick),
        resume_msgs=parse_resume_messages(req.resume_working_messages_json),
        publish_job_event=make_job_publisher(store),
    )
    return StreamingResponse(
        turn_event_stream(ctx),
        media_type="text/event-stream",
        # A client starting a new chat needs the id before ``done``: approvals
        # and Stop are addressed by session.
        headers={**SSE_HEADERS, "X-Session-Id": session.id},
    )
