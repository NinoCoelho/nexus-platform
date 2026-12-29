# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Request-side resolution for POST /chat/stream.

Everything that happens *before* the SSE generator exists: secret masking,
surface tagging, session resolution, the 409 guards, the queued-ack
short-circuit, model-id resolution and resume-message parsing. Split out of
``chat_stream.chat_stream_route`` (no behavior change).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import HTTPException, Request
from fastapi import status as _status
from fastapi.responses import StreamingResponse

from ...agent.context import QUICK_CONTEXT
from ...redact import redact_sensitive_text
from ..hitl_routing import CHROME_PANEL_CONTEXT as _CHROME_PANEL_CONTEXT
from ..project_store import ProjectStore
from ..schemas import ChatRequest
from ..session_store import SessionStore

log = logging.getLogger(__name__)

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

# Shared constant — server/hitl_routing gates chrome prompts by this exact
# sessions.context prefix (single source of truth).
_SURFACE_CONTEXTS = {
    "chrome-extension": _CHROME_PANEL_CONTEXT,
    "ios": "iOS app",
    "satellite": "Satellite point & chat",
    "satellite-quick": QUICK_CONTEXT,
}

KNOWN_SURFACES = ("web", "chrome-extension", "ios", "satellite", "satellite-quick")


def mask_secrets(req: ChatRequest, request: Request) -> None:
    """Server-side secret backstop (never 422: mask, log, continue).

    The UI's pre-send modal is the primary control; this catches messages
    that bypass the UI (curl, scripts) or API-key-shaped strings the UI's
    narrower regex set missed. The UI sets ``X-Bypass-Secret-Guard: 1`` when
    the user explicitly chose "Send anyway".
    """
    if request.headers.get("x-bypass-secret-guard") == "1":
        return
    original = req.message
    redacted = redact_sensitive_text(original)
    if redacted != original:
        log.warning(
            "secret-shaped string detected in chat input "
            "(session=%s); persisting redacted form",
            req.session_id or "<new>",
        )
        req.message = redacted


def resolve_surface(req: ChatRequest) -> tuple[str, str | None]:
    """Return ``(surface, surface_context)``.

    The surface context is an *ownership* stamp, not a label: hitl_routing
    reads the "Chrome side panel" prefix to decide that the panel — and not
    the web UI's global popup or push — owns a session's prompts. So it may
    only describe a session this request creates.
    """
    surface = req.surface if req.surface in KNOWN_SURFACES else "web"
    context = _SURFACE_CONTEXTS.get(surface) if req.session_id is None else None
    return surface, context


def _conflict(reason: str, session_id: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(
        status_code=_status.HTTP_409_CONFLICT,
        detail={"reason": reason, **extra, "session_id": session_id, "message": message},
    )


def session_clearing_conflict(session_id: str) -> HTTPException:
    return _conflict(
        "session_clearing",
        session_id,
        "the session context is being cleared; retry in a moment",
    )


def guard_parked_form(store: SessionStore, session_id: str) -> None:
    """409 if a long-running form is parked on this session.

    The agent's previous turn is waiting for an async answer; starting a new
    turn now would orphan the parked tool_call. Confirm/text/choice timeouts
    don't park, so this only fires when a long-running form is outstanding.
    """
    parked = store.list_pending_for_session(session_id, kind="form")
    if parked:
        rid = parked[0]["request_id"]
        raise HTTPException(
            status_code=_status.HTTP_409_CONFLICT,
            detail={
                "reason": "parked_form",
                "request_id": rid,
                "session_id": session_id,
                "message": (
                    "answer the parked form first via "
                    f"/chat/{session_id}/hitl/{rid}/answer"
                ),
            },
        )


def try_queue_on_active_turn(
    req: ChatRequest, store: SessionStore, session_id: str, surface: str, turn_mode: str
) -> StreamingResponse | None:
    """Queue-then-inject: enqueue on an active runner and answer a ``queued`` ack.

    A message that arrives while this session's turn is still running is
    queued on the runner instead of starting a parallel loop (two loops would
    race on replace_history). Returns ``None`` when no runner is active or it
    finalized between the check and the enqueue (caller starts a normal turn).
    """
    from ..services.chat_turn_runner import get_running_turn as _get_running_turn
    from .chat_slash import is_slash_command as _is_slash_command

    runner = _get_running_turn(session_id)
    if runner is None:
        return None
    if _is_slash_command(req.message) or req.attachments:
        raise _conflict(
            "turn_active",
            session_id,
            "a turn is still processing; wait for it to finish "
            "before running slash commands or sending attachments",
        )
    qid = runner.enqueue(req.message, origin=surface, mode=turn_mode)
    if qid is None:
        return None
    from ..events import SessionEvent as _SessionEvent
    from ..message_display import display_user_text as _display_text

    store.publish(session_id, _SessionEvent(
        kind="user_enqueued",
        data={
            "type": "user_enqueued",
            "qid": qid,
            "text": _display_text(req.message),
            "session_id": session_id,
        },
    ))

    async def _queued_ack() -> AsyncIterator[str]:
        yield "event: queued\ndata: " + json.dumps({"qid": qid, "session_id": session_id}) + "\n\n"

    return StreamingResponse(
        _queued_ack(),
        media_type="text/event-stream",
        headers={**SSE_HEADERS, "X-Session-Id": session_id},
    )


QUICK_MODEL = "strategy:economy"


async def resolve_model_id(
    req: ChatRequest, store: SessionStore, project_id: str | None, *, quick: bool = False
) -> str:
    """Fixed routing: legacy ``model: "auto"`` means "configured default".

    Per-bot model pin: ``projects.model`` beats the composer's passive seed
    (default/last-used) but loses to an explicit different pick — see
    ``resolve_model_with_bot_pin``.
    """
    if quick:
        # Cheapest allowed model (vision-capable when the turn carries an image):
        # the gateway ranks by the economy policy. Never taken from the client.
        return QUICK_MODEL
    model_id = req.model if req.model and req.model != "auto" else ""
    if not project_id:
        return model_id
    try:
        from ...agent.bots import resolve_model_with_bot_pin
        from ...config_file import load_cached

        project = await asyncio.to_thread(ProjectStore(store._db_path).get, project_id)
        if project is not None:
            cfg = load_cached()
            model_id = resolve_model_with_bot_pin(
                model_id,
                getattr(project, "model", ""),
                default_model=getattr(cfg.agent, "default_model", ""),
                last_used_model=getattr(cfg.agent, "last_used_model", ""),
            )
    except Exception:  # noqa: BLE001 — override resolution is best-effort
        log.debug("per-bot model pin lookup failed", exc_info=True)
    return model_id


def parse_resume_messages(raw: str | None) -> list | None:
    if not raw:
        return None
    from ...agent.llm import ChatMessage as _LCM
    from ...agent.llm import Role as _LR

    out: list = []
    for rm in json.loads(raw):
        tcs = None
        if rm.get("tool_calls"):
            from loom.types import ToolCall as _TC
            tcs = [_TC(id=tc["id"], name=tc["name"], arguments=tc["arguments"]) for tc in rm["tool_calls"]]
        out.append(_LCM(
            role=_LR(rm["role"]),
            content=rm["content"],
            tool_calls=tcs,
            tool_call_id=rm.get("tool_call_id"),
            name=rm.get("name"),
        ))
    return out
