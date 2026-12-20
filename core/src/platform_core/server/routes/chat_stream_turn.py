# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""SSE generator for POST /chat/stream.

``turn_event_stream`` is the body of what used to be the nested
``event_generator`` closure in ``chat_stream_route``; the closure state now
lives in :class:`TurnCtx` and each phase is its own function.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from ...agent.bots import TEAM_MARKER, team_followup_messages
from ...agent.chat_mode import CURRENT_MODE
from ...agent.context import CURRENT_SESSION_ID
from ...agent.loop import Agent
from ...agent.team_router import RECENT_LINES, route_team_decision
from ..job_tracker import JobTracker
from ..project_store import ProjectStore
from ..schemas import ChatRequest
from ..session_store import SessionStore
from ._sse import keepalive
from ._streaming import TurnAccumulator
from .chat import _inflight_turns
from .chat_stream_request import session_clearing_conflict

log = logging.getLogger(__name__)

_HIDDEN_SEED = "<!-- nx:hidden-seed -->"
_MAX_MESSAGE_CHARS = 50_000


@dataclass
class TurnCtx:
    """State the old closure captured from ``chat_stream_route``."""

    req: ChatRequest
    agent: Agent
    store: SessionStore
    tracker: JobTracker
    session: Any
    surface: str
    turn_mode: str
    model_id: str
    resume_msgs: list | None
    publish_job_event: Callable[[str, dict[str, Any]], None]


def make_job_publisher(store: SessionStore) -> Callable[[str, dict[str, Any]], None]:
    def _publish_job_event(kind: str, data: dict[str, Any]) -> None:
        from ..events import SessionEvent
        store.publish("__jobs__", SessionEvent(kind=kind, data=data))

    return _publish_job_event


class _ContextTokens:
    """ContextVar bindings for the stream (local to the generator's context,
    so concurrent streams don't stomp on each other)."""

    def __init__(self, session: Any, mode: str) -> None:
        # Any ask_user call inside the turn knows which session to publish on.
        self.session = CURRENT_SESSION_ID.set(session.id)
        self.mode = CURRENT_MODE.set(mode)
        from ...agent.context import ALLOWED_TOOLS, allowed_tools_for_context
        self.allowed = ALLOWED_TOOLS.set(
            allowed_tools_for_context(getattr(session, "context", None))
        )

    def reset(self) -> None:
        from ...agent.context import ALLOWED_TOOLS
        CURRENT_SESSION_ID.reset(self.session)
        CURRENT_MODE.reset(self.mode)
        ALLOWED_TOOLS.reset(self.allowed)


def _empty_done(session_id: str, model_id: str) -> str:
    return json.dumps({
        "type": "done",
        "session_id": session_id,
        "reply": "",
        "trace": [],
        "skills_touched": [],
        "iterations": 0,
        "messages": None,
        "usage": {"input_tokens": 0, "output_tokens": 0, "tool_calls": 0, "model": model_id},
    }) + "\n"


def _rollback_hidden_seed(ctx: TurnCtx) -> None:
    """Retry (hidden-seed marker): drop the last failed assistant turn from
    the loaded history so the retry starts clean instead of replaying broken
    tool_calls."""
    session = ctx.session
    if ctx.req.message.startswith(_HIDDEN_SEED) and session.history:
        from ...agent.llm import Role as _R
        while session.history and session.history[-1].role == _R.TOOL:
            session.history.pop()
        if session.history and session.history[-1].role == _R.ASSISTANT:
            session.history.pop()


async def _slash_stream(
    ctx: TurnCtx, handler: Any, pre_turn_history: list, turn_job_id: str, tokens: _ContextTokens,
) -> AsyncIterator[str]:
    """Slash-command fast path: the handler streams its own delta + done
    events and replaces the session history, without the agent loop."""
    session_id = ctx.session.id
    current = asyncio.current_task()
    if current is not None:
        _inflight_turns[session_id] = current
    try:
        async for chunk in handler(
            store=ctx.store,
            session_id=session_id,
            pre_turn_history=pre_turn_history,
            user_message=ctx.req.message,
        ):
            yield chunk
    finally:
        tokens.reset()
        ctx.tracker.done(turn_job_id, publish_fn=ctx.publish_job_event)
        if _inflight_turns.get(session_id) is current:
            _inflight_turns.pop(session_id, None)


def _oversize_frames(ctx: TurnCtx) -> list[str] | None:
    """Pre-send size guard: reject oversized messages BEFORE persisting them
    (a huge paste would otherwise wedge the session on every later pre-flight
    overflow check, with no UI recovery path)."""
    msg_len = len(ctx.req.message or "")
    if msg_len <= _MAX_MESSAGE_CHARS:
        return None
    err = json.dumps({
        "type": "error",
        "detail": (
            f"Message too long ({msg_len:,} characters). "
            f"Maximum is {_MAX_MESSAGE_CHARS:,} characters."
        ),
        "reason": "message_too_large",
        "retryable": False,
        "status_code": None,
        "actions": ["compact_history", "new_session"],
    }) + "\n"
    return [err, _empty_done(ctx.session.id, ctx.model_id)]


def _resolve_attachments(req: ChatRequest) -> list[Any]:
    """Resolve attachments BEFORE the context pre-check so their token cost
    is part of the budget (a ContentPart holds a vault path, not bytes)."""
    parts: list[Any] = []
    try:
        from ...agent.llm import ContentPart as _CP
        from ...multimodal import sniff_mime as _sniff_mime

        def _classify_kind(mime: str) -> str:
            if mime.startswith("image/"):
                return "image"
            if mime.startswith("audio/"):
                return "audio"
            return "document"

        for att in (req.attachments or []):
            mime = att.mime_type or _sniff_mime(att.vault_path)
            parts.append(_CP(kind=_classify_kind(mime), vault_path=att.vault_path, mime_type=mime))
    except Exception:
        log.exception("attachment resolution failed")
    return parts


async def _precheck_context(
    ctx: TurnCtx, history: list, attachment_parts: list[Any],
) -> tuple[list, dict | None]:
    """Make room for the incoming turn by compacting/trimming the history.
    Only errors when the message itself cannot fit."""
    from ..services.turn_launcher import precheck_context_window

    idle_seconds: float | None = None
    try:
        import time as _time

        _created, _updated = ctx.store.get_session_timestamps(ctx.session.id)
        if _updated:
            idle_seconds = max(0.0, _time.time() - _updated)
    except Exception:  # noqa: BLE001 — idle checkpoint is best-effort
        pass
    return await precheck_context_window(
        history,
        ctx.req.message,
        ctx.model_id,
        provider=getattr(ctx.agent, "_nexus_provider", None),
        session_id=ctx.session.id,
        attachment_parts=attachment_parts,
        idle_seconds=idle_seconds,
    )


async def _team_auto_route(ctx: TurnCtx, history: list) -> tuple[str, list[str]]:
    """Team auto-router (mode="auto"): routes a no-mention message to the most
    relevant member via local fastembed similarity. Fails open (lead answers).
    Returns ``(message_prefix, extra_pass_messages)``."""
    prefix = ""
    extra_passes: list[str] = []
    store, session = ctx.store, ctx.session
    try:
        team = store.get_team(session.id)
        if team and team.get("mode") == "auto":
            recent: list[str] = []
            for m in reversed(history[-RECENT_LINES * 2 :]):
                c = getattr(m, "content", m) if not isinstance(m, str) else m
                if isinstance(c, str) and c.strip():
                    recent.append(c.strip())
                if len(recent) >= RECENT_LINES:
                    break
            recent = list(reversed(recent))

            decision, handles = await route_team_decision(
                team=team,
                message=ctx.req.message,
                recent_lines=recent,
                project_store=ProjectStore(store._db_path),
            )
            if decision.mode == "single" and decision.chosen:
                handle = handles.get(decision.chosen, "")
                if handle and decision.chosen != session.project_id:
                    prefix = f"{TEAM_MARKER}@{handle}\n"
            elif decision.mode == "several" and decision.several:
                second = handles.get(decision.several[1], "")
                if second:
                    extra_passes = [f"{TEAM_MARKER}@{second}"]
    except Exception:
        log.debug("team auto-router failed", exc_info=True)
    return prefix, extra_passes


def _persist_user_message(
    ctx: TurnCtx, history: list, attachment_parts: list[Any], effective_message: str,
) -> None:
    """Eagerly persist the user message so a crash between POST and the first
    delta doesn't lose the prompt. With attachments, persist a multipart
    ``content`` list so reload-from-DB still shows the refs."""
    req = ctx.req
    try:
        from ...agent.llm import ChatMessage as _CM
        from ...agent.llm import ContentPart as _CP
        from ...agent.llm import Role as _R

        if attachment_parts:
            user_content: Any = (
                [_CP(kind="text", text=req.message)] if req.message else []
            ) + attachment_parts
            user_msg = _CM(role=_R.USER, content=user_content)
        else:
            user_msg = _CM(role=_R.USER, content=effective_message)
        ctx.store.replace_history(
            ctx.session.id,
            history + [user_msg],
            origins=[None] * len(history) + [ctx.surface],
        )
    except Exception:
        log.exception("pre-turn user message persist failed")


def _schedule_autotitle(ctx: TurnCtx, history: list) -> None:
    """LLM autotitle **concurrent** with the agent loop on the first user turn.
    Gated on ``provider_registry`` so test stubs (scripted FakeProvider, no
    registry) skip the call and aren't disrupted."""
    if not history and getattr(ctx.agent, "_provider_registry", None) is not None:
        from ...aio_util import spawn_background
        from .chat_stream_helpers import maybe_autotitle_via_llm
        spawn_background(
            maybe_autotitle_via_llm(
                store=ctx.store,
                agent=ctx.agent,
                session_id=ctx.session.id,
                user_message=ctx.req.message,
            )
        )


def _enqueue_capability_probe(ctx: TurnCtx, attachment_parts: list[Any]) -> None:
    """Lazy capability probe (providers/probe.py) — same fire-and-forget
    enqueue as launch_turn; this route builds its own ChatTurnRunner."""
    try:
        from ...providers.probe import get_probe_service

        has_media = any(
            getattr(p, "kind", "") in ("image", "audio", "document")
            for p in (attachment_parts or [])
        )
        get_probe_service().enqueue_if_uncached(ctx.model_id, has_media=has_media)
    except Exception:  # noqa: BLE001, S110 — probing must never break a turn
        pass


def _select_model(ctx: TurnCtx, history: list, attachment_parts: list[Any]) -> tuple[Any, str]:
    """Model routing through the single chokepoint (routing/pipeline.py).
    Returns ``(routing_result | None, model_for_turn)``; on error keeps the
    resolved model id."""
    try:
        from ...routing.pipeline import select_turn_model

        result = select_turn_model(
            message=ctx.req.message,
            session_id=ctx.session.id,
            project_id=ctx.session.project_id,
            attachment_parts=attachment_parts,
            history_length=len(history),
            surface=ctx.surface,
            model_id=ctx.model_id or "",
            agent=ctx.agent,
        )
        return result, result.model_id
    except Exception:
        log.debug("Model routing failed, using default model", exc_info=True)
        return None, ctx.model_id


def _start_runner(
    ctx: TurnCtx, history: list, attachment_parts: list[Any], effective_message: str,
    turn_job_id: str, routing_result: Any, model_for_turn: str, is_voice: bool,
) -> Any:
    from ..services.chat_turn_runner import ChatTurnRunner, SessionClearingError

    session = ctx.session
    runner = ChatTurnRunner(
        agent=ctx.agent,
        store=ctx.store,
        session_id=session.id,
        message=effective_message,
        context=session.context or "",
        model_id=model_for_turn,
        pre_turn_history=history,
        attachment_parts=attachment_parts or None,
        resume_working_messages=ctx.resume_msgs,
        tracker=ctx.tracker,
        turn_job_id=turn_job_id,
        publish_job_event=ctx.publish_job_event,
        is_voice=is_voice,
        origin=ctx.surface,
        routing=(routing_result.as_event_payload() if routing_result else None),
        reasoning=ctx.req.reasoning,
        mode=ctx.turn_mode,
    )
    try:
        runner.start()
    except SessionClearingError:
        # clear-context started between the check and the start.
        try:
            ctx.tracker.done(turn_job_id, publish_fn=ctx.publish_job_event)
        except Exception:
            pass
        raise session_clearing_conflict(session.id) from None
    return runner


def _publish_turn_bot_marker(ctx: TurnCtx, effective_message: str) -> None:
    """Mention routing marker: when this message @mentions another bot (or the
    coordinator by name), its persona answers. UI hint only — the actual
    routing happens at LLM-call time in the prompt builder. Team chats only."""
    session = ctx.session
    try:
        from ...agent.bots import resolve_mention_target, session_has_team

        target = (
            resolve_mention_target(effective_message, own_project_id=session.project_id)
            if session_has_team(session.id)
            else None
        )
        bot_info = None
        if target is not None:
            kind, val = target
            if kind == "bot":
                bot_info = {"id": val.id, "handle": val.handle, "name": val.name}
            else:
                from ...coordinator import get_service as _get_coord_svc

                svc = _get_coord_svc()
                if not (svc and svc.is_coordinator(session.id)):
                    bot_info = dict(val)  # self-mention in master → no marker
        if bot_info is not None:
            from ..events import SessionEvent as _SE

            ctx.store.publish(session.id, _SE(kind="turn_bot", data={
                "type": "turn_bot",
                "session_id": session.id,
                "bot": bot_info,
            }))
    except Exception:
        log.debug("turn_bot marker publish failed", exc_info=True)


def _enqueue_team_passes(ctx: TurnCtx, runner: Any, extra_passes: list[str]) -> None:
    """Team (group chat) round passes + auto-router extra passes, queued
    **chain-only** so each runs as its own turn (persona switch per member)."""
    store, session_id = ctx.store, ctx.session.id

    def _enqueue(follow: str) -> None:
        qid = runner.enqueue(follow, origin="team", chain_only=True)
        if qid:
            from ..events import SessionEvent as _SE

            store.publish(session_id, _SE(kind="user_enqueued", data={
                "type": "user_enqueued",
                "qid": qid,
                "text": follow.replace(TEAM_MARKER, "").strip(),
                "session_id": session_id,
            }))

    try:
        team = store.get_team(session_id)
        for follow in team_followup_messages(
            team, ctx.req.message, project_store=ProjectStore(store._db_path)
        ):
            _enqueue(follow)
        for follow in extra_passes:
            _enqueue(follow)
    except Exception:
        log.debug("team followup enqueue failed", exc_info=True)


async def _forward_bus_events(store: SessionStore, session_id: str) -> AsyncIterator[str]:
    """Subscribe to the session bus and forward events as SSE frames. A client
    disconnect only kills this subscriber; the detached runner keeps going."""
    acc_sub = TurnAccumulator()
    try:
        async for sevent in keepalive(store.subscribe_with_replay(session_id), interval=15.0):
            if sevent is None:
                yield ": ping\n\n"
                continue
            for frame in acc_sub.process_event(sevent.data):
                yield frame
            # `done` no longer closes the stream — a queued follow-up may
            # chain into another turn; the runner's `turn_settled` closes it.
            if sevent.data.get("type") == "turn_settled":
                break
    except asyncio.CancelledError:
        pass


async def turn_event_stream(ctx: TurnCtx) -> AsyncIterator[str]:
    req, store, session = ctx.req, ctx.store, ctx.session
    _rollback_hidden_seed(ctx)
    # Snapshot the pre-turn history so partial-persistence on abnormal exit
    # can rebuild "history + user + partial assistant" without double-appending.
    pre_turn_history = list(session.history)
    tokens = _ContextTokens(session, ctx.turn_mode)

    turn_job_id = ctx.tracker.start(
        type="chat_turn",
        label=req.message[:80] if req.message else "Turn",
        session_id=session.id,
        publish_fn=ctx.publish_job_event,
    )

    from .chat_slash import dispatch as _slash_dispatch
    from .chat_slash import is_slash_command
    slash = is_slash_command(req.message)
    handler = _slash_dispatch(slash) if slash else None
    if handler is not None:
        async for chunk in _slash_stream(ctx, handler, pre_turn_history, turn_job_id, tokens):
            yield chunk
        return

    oversize = _oversize_frames(ctx)
    if oversize is not None:
        for frame in oversize:
            yield frame
        return

    attachment_parts = _resolve_attachments(req)
    pre_turn_history, ctx_err = await _precheck_context(ctx, pre_turn_history, attachment_parts)
    if ctx_err is not None:
        yield json.dumps({"type": "error", **ctx_err}) + "\n"
        yield _empty_done(session.id, ctx.model_id)
        return

    # Runs before persistence so the modified message lands in history.
    auto_prefix, auto_extra_passes = await _team_auto_route(ctx, pre_turn_history)
    effective_message = auto_prefix + req.message

    _persist_user_message(ctx, pre_turn_history, attachment_parts, effective_message)
    _schedule_autotitle(ctx, pre_turn_history)

    # Stash the input mode so notify_user knows whether to TTS the message.
    store._latest_input_mode = getattr(store, "_latest_input_mode", {})  # type: ignore[attr-defined]
    store._latest_input_mode[session.id] = req.input_mode  # type: ignore[attr-defined]
    store._last_global_input_mode = req.input_mode  # type: ignore[attr-defined]
    is_voice = req.input_mode == "voice"

    # The agent loop runs as a detached task that survives client disconnects;
    # a reconnecting client resumes via GET /chat/{sid}/turn/stream.
    store.clear_replay(session.id)
    _enqueue_capability_probe(ctx, attachment_parts)
    routing_result, model_for_turn = _select_model(ctx, pre_turn_history, attachment_parts)

    runner = _start_runner(
        ctx, pre_turn_history, attachment_parts, effective_message,
        turn_job_id, routing_result, model_for_turn, is_voice,
    )
    _publish_turn_bot_marker(ctx, effective_message)
    _enqueue_team_passes(ctx, runner, auto_extra_passes)

    try:
        async for frame in _forward_bus_events(store, session.id):
            yield frame
    finally:
        try:
            tokens.reset()
        except ValueError:
            log.debug("CURRENT_SESSION_ID reset across contexts")

