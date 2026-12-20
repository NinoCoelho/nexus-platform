# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared turn-launch service — programmatic entry into the chat pipeline.

Encapsulates the pre-turn steps that ``POST /chat/stream`` performs
(parked-form guard, active-turn queueing, size cap, context-window
pre-check with auto-compaction, eager user-message persist, autotitle,
detached ``ChatTurnRunner`` start) so non-HTTP callers drive turns with
the exact same semantics as the UI: queue-then-
inject, chaining, mid-turn compaction and HITL all behave identically.

The HTTP route keeps its SSE-specific control flow; the context-window
pre-check lives here so both paths share one source of truth.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

# Team auto-router (mode="auto"): local fastembed routing, zero new deps.
from ...agent.bots import TEAM_MARKER, team_followup_messages
from ...agent.team_router import RECENT_LINES, route_team_decision
from ...config_file import load_cached as load_config
from ...routing.pipeline import TurnRoutingResult, select_turn_model
from ..events import SessionEvent
from ..project_store import ProjectStore
from ..session_store import SessionStore

if TYPE_CHECKING:
    from ...agent.loop import Agent
    from ..job_tracker import JobTracker
    from .chat_turn_runner import ChatTurnRunner

log = logging.getLogger(__name__)

_MAX_MESSAGE_CHARS = 50_000


@dataclass
class LaunchOutcome:
    """Result of ``launch_turn``.

    Exactly one of:
    - ``runner`` set, ``queued`` False — a fresh turn was started; events
      flow on the session bus (replay buffer was reset for this turn).
    - ``runner`` set, ``queued`` True — the message was enqueued on the
      active runner (mid-turn injection or chained follow-up); events for
      it arrive on the *already running* stream.
    - ``error`` set — the message was rejected before persisting.
    """

    runner: ChatTurnRunner | None = None
    queued: bool = False
    error: str | None = None
    # Structured form of ``error`` when one is available (reason / actions /
    # token counts), so a caller that can render more than a string — an API
    # consumer, say — isn't limited to the text.
    error_payload: dict[str, Any] | None = None
    session_id: str = ""
    pre_turn_history: list[Any] = field(default_factory=list)


def _resolve_context_window(model_id: str) -> tuple[str, int]:
    """``(effective_model, window)`` — configured, else known, else fallback.

    Never returns 0 for the window. Returning 0 is what used to disable this
    whole gate for any model missing from the registry, which meant the
    newest models got the *least* protection.
    """
    from ...agent.loop.overflow import effective_context_window

    cfg = load_config()
    effective_model = model_id or getattr(cfg.agent, "default_model", "")
    configured = 0
    for entry in cfg.models:
        if entry.id == effective_model or entry.model_name == effective_model:
            configured = int(entry.context_window or 0)
            break
    return effective_model, effective_context_window(effective_model, configured)


@dataclass
class _Precheck:
    """Mutable working state of one ``precheck_context_window`` run."""

    history: list[Any]
    incoming_tokens: int
    history_tokens: int
    budget: int
    ctx_window: int
    effective_model: str
    session_id: str | None
    provider: Any | None

    @property
    def total(self) -> int:
        return self.history_tokens + self.incoming_tokens

    def adopt_if_smaller(self, candidate: list[Any]) -> bool:
        """Keep ``candidate`` only when it is strictly smaller than the history."""
        from ...agent.loop.overflow import estimate_tokens as _est_tok

        new_tokens = _est_tok(candidate) if candidate else 0
        if candidate and new_tokens < self.history_tokens:
            self.history = candidate
            self.history_tokens = new_tokens
            return True
        return False


async def _idle_checkpoint(st: _Precheck, idle_seconds: float | None) -> None:
    """Checkpoint a long-idle session into a summary (docstring step 2)."""
    if not (st.history and idle_seconds is not None and idle_seconds > 0):
        return
    idle_hours = float(getattr(load_config().agent, "idle_compact_hours", 12.0) or 0)
    if not (idle_hours > 0 and idle_seconds >= idle_hours * 3600):
        return
    from ...agent.loop.zones import classify_zone

    zone = classify_zone(st.total, st.budget)
    if zone not in ("yellow", "orange", "red"):
        return
    log.info(
        "precheck: idle checkpoint (%.1fh idle, zone=%s) before turn on session %s",
        idle_seconds / 3600, zone, st.session_id,
    )
    try:
        from ...agent.loop.compact import compact_and_summarize

        checkpointed, report = await compact_and_summarize(
            list(st.history),
            context_window=st.ctx_window,
            session_id=st.session_id,
            model_id=st.effective_model,
            provider=st.provider,
            strategy="auto",
        )
        if st.adopt_if_smaller(checkpointed) and report is not None:
            log.info(
                "precheck: idle checkpoint compacted %d→%d tokens",
                report.tokens_before, report.tokens_after,
            )
    except Exception:
        log.warning("precheck: idle checkpoint failed", exc_info=True)


async def _compact_over_budget(st: _Precheck, too_many: bool) -> None:
    """Run ``compact_and_summarize`` and keep any improvement, even partial."""
    from ...agent.loop.compact import compact_and_summarize

    reason = "over budget" if st.total > st.budget else "message count"
    log.info(
        "precheck: history needs compaction (%s): ~%d + %d incoming vs %d usable",
        reason, st.history_tokens, st.incoming_tokens, st.budget,
    )
    try:
        compacted, report = await compact_and_summarize(
            list(st.history),
            context_window=st.ctx_window,
            session_id=st.session_id,
            model_id=st.effective_model,
            provider=st.provider,
            strategy="auto",
            # When only the message count tripped, the zone is still
            # green and nothing else would act — forcing the summary
            # is the whole point of the trigger, and collapsing those
            # turns is what brings the count back down.
            force_summarize=too_many and st.total <= st.budget,
        )
    except Exception:
        log.warning("precheck: compact_and_summarize failed", exc_info=True)
        compacted, report = list(st.history), None

    # Keep any improvement. The old gate discarded a smaller history
    # unless it fully fit, then reported failure — strictly worse than
    # using what it had.
    if st.adopt_if_smaller(compacted) and report is not None:
        log.info(
            "precheck: compacted %d→%d tokens (summarized=%s)",
            report.tokens_before, report.tokens_after, report.summarized,
        )


def _hard_trim_to_fit(st: _Precheck) -> None:
    """Deterministic guarantee: force the fit rather than refusing the turn."""
    from ...agent.loop.compact import hard_trim

    target = max(0, st.budget - st.incoming_tokens)
    if target <= 0:
        return
    trimmed, elided = hard_trim(
        list(st.history), target_tokens=target, session_id=st.session_id,
    )
    st.adopt_if_smaller(trimmed)
    if elided:
        log.warning(
            "precheck: hard-trimmed %d message(s) from session %s "
            "to fit the context window",
            elided, st.session_id,
        )


def _model_too_small_error(st: _Precheck) -> dict[str, Any]:
    """The fixed per-call cost fills the window on its own: a model problem.

    No message of any size can fit, so "shorten it" would be a lie — this is
    the small-model signature.
    """
    from ...agent.loop.overflow import (
        output_headroom_for,
        profile_for_window,
        tools_and_system_overhead,
    )

    profile = profile_for_window(st.ctx_window)
    overhead = tools_and_system_overhead(profile)
    log.error(
        "precheck: fixed cost (~%d overhead at the %s prompt profile "
        "+ %d headroom) fills the %d-token window — no turn can fit "
        "(session=%s)",
        overhead, profile, output_headroom_for(st.ctx_window),
        st.ctx_window, st.session_id,
    )
    return {
        "detail": (
            f"This model can't host this conversation: system prompt "
            f"and tools (~{overhead:,} tokens) plus reply headroom "
            f"fill its {st.ctx_window:,}-token window before any message "
            f"fits. Switch to a model with a larger context window."
        ),
        "reason": "model_too_small_for_prompt",
        "retryable": False,
        "status_code": None,
        "actions": ["switch_model"],
        "estimated_input_tokens": st.incoming_tokens,
        "context_window": st.ctx_window,
    }


def _final_precheck_error(st: _Precheck) -> dict[str, Any] | None:
    """The only failures left: a message too big alone, or a backstop overflow."""
    if st.incoming_tokens > st.budget:
        if st.budget <= 0:
            return _model_too_small_error(st)
        return {
            "detail": (
                f"This message is too large for the model's context window on its "
                f"own (~{st.incoming_tokens:,} tokens vs {st.budget:,} usable of "
                f"{st.ctx_window:,}). Shorten it, split it across turns, or switch to "
                f"a model with a larger window."
            ),
            "reason": "message_too_large",
            "retryable": False,
            "status_code": None,
            "actions": ["compact_history", "new_session"],
            "estimated_input_tokens": st.incoming_tokens,
            "context_window": st.ctx_window,
        }
    if st.total > st.budget:
        # Should be unreachable: hard_trim guarantees a fit. Kept as a
        # loud backstop rather than silently handing an oversized payload
        # to the provider.
        log.error(
            "precheck: still over budget after hard_trim "
            "(total=%d, budget=%d, session=%s)",
            st.total, st.budget, st.session_id,
        )
        return {
            "detail": (
                f"Could not fit this conversation into the model's context window "
                f"(~{st.total:,} tokens vs {st.budget:,} usable). Start a new chat, "
                f"or set a larger context_window for this model in settings."
            ),
            "reason": "context_overflow",
            "retryable": True,
            "status_code": None,
            "actions": ["compact_history", "new_session"],
            "estimated_input_tokens": st.total,
            "context_window": st.ctx_window,
        }
    return None


async def precheck_context_window(
    pre_turn_history: list[Any],
    message: str,
    model_id: str,
    *,
    provider: Any | None = None,
    session_id: str | None = None,
    attachment_parts: list[Any] | None = None,
    idle_seconds: float | None = None,
) -> tuple[list[Any], dict[str, Any] | None]:
    """Make room for the incoming turn; only error if the *message* can't fit.

    Returns ``(history_maybe_compacted, error_payload_or_None)``. The error
    payload mirrors the shape the /chat/stream SSE ``error`` frame uses.

    This is the gate in front of every turn (web, coordinator), so
    it is the one place a user actually got stuck. It used to run a single
    tool-shrink pass, throw that pass away unless it fully solved the problem,
    and then hard-refuse with ``retryable: False`` — on a history of mostly
    prose there was no recovery at all. Now it escalates through the full
    pipeline and finishes with the deterministic trimmer, so history size can
    no longer block a turn:

    1. estimate history + message + attachments against the usable window,
    2. **idle checkpoint** — when ``idle_seconds`` exceeds
       ``[agent].idle_compact_hours`` and the history is at least in the
       yellow zone, checkpoint it into a summary before anything else (a
       days-old session resumes in a fresh, cheap window instead of paying a
       full uncached prefill on message one),
    3. if over budget (or the history is simply too long), run
       ``compact_and_summarize`` and keep the result whenever it is smaller,
       even if it didn't fully solve the problem,
    4. if still over, ``hard_trim`` to force a fit (LLM-free, guaranteed),
    5. error only when the incoming message *by itself* doesn't fit, which
       the user can act on by shortening it.

    Best-effort: any internal failure degrades to "no error" so a bug here
    can never block chat.
    """
    st: _Precheck | None = None
    try:
        from ...agent.loop.overflow import check_message_count, usable_tokens
        from ...agent.loop.overflow import estimate_tokens as _est_tok

        effective_model, ctx_window = _resolve_context_window(model_id)
        incoming: list[Any] = [
            type("M", (), {"content": message, "tool_calls": [], "role": "user"})()
        ]
        if attachment_parts:
            incoming.append(
                type("M", (), {"content": list(attachment_parts), "tool_calls": [], "role": "user"})()
            )
        st = _Precheck(
            history=pre_turn_history,
            incoming_tokens=_est_tok(incoming),
            history_tokens=_est_tok(pre_turn_history) if pre_turn_history else 0,
            budget=usable_tokens(ctx_window),
            ctx_window=ctx_window,
            effective_model=effective_model,
            session_id=session_id,
            provider=provider,
        )
        # A long tail of small messages can stay under budget while still
        # carrying hundreds of stale turns, so message count is a trigger too.
        too_many = check_message_count(pre_turn_history)

        await _idle_checkpoint(st, idle_seconds)
        if st.history and (st.total > st.budget or too_many):
            await _compact_over_budget(st, too_many)
            if st.total > st.budget:
                _hard_trim_to_fit(st)
        err = _final_precheck_error(st)
        if err is not None:
            return st.history, err
    except Exception:
        log.debug("pre-send context-window check failed", exc_info=True)
    return (st.history if st is not None else pre_turn_history), None


def _default_publish_job_event(store: SessionStore) -> Callable[[str, dict], None]:
    def _publish(kind: str, data: dict[str, Any]) -> None:
        store.publish("__jobs__", SessionEvent(kind=kind, data=data))

    return _publish


@dataclass(frozen=True)
class TurnRequest:
    """Everything ``launch_turn`` needs to start one turn (see its docstring)."""

    agent: Agent
    store: SessionStore
    tracker: JobTracker
    session: Any
    message: str
    model_id: str = ""
    attachment_parts: list[Any] | None = None
    publish_job_event: Callable[[str, dict], None] | None = None
    is_voice: bool = False
    autotitle_message: str | None = None
    origin: str = "web"
    chain_only: bool = False
    reasoning: str | None = None


def _clearing_outcome(session_id: str) -> LaunchOutcome:
    return LaunchOutcome(
        error="session_clearing: the session context is being cleared",
        error_payload={"reason": "session_clearing", "session_id": session_id},
        session_id=session_id,
    )


def _enqueue_capability_probe(model_id: str, attachment_parts: list[Any] | None) -> None:
    """Lazy capability probe (providers/probe.py): fire-and-forget enqueue.

    The turn itself keeps using the static capability resolution; the probe
    result only benefits later turns. Media-carrying turns get high priority
    so the model actually receiving an image jumps the queue. Never let probe
    wiring break a turn.
    """
    try:
        from ...providers.probe import get_probe_service

        has_media = any(
            getattr(p, "kind", "") in ("image", "audio", "document")
            for p in (attachment_parts or [])
        )
        get_probe_service().enqueue_if_uncached(model_id, has_media=has_media)
    except Exception:  # noqa: BLE001, S110 — probing must never break a turn
        pass


def _idle_seconds(store: SessionStore, session_id: str) -> float | None:
    """Seconds since the last write on the session (feeds the idle checkpoint)."""
    try:
        import time as _time

        _created, _updated = store.get_session_timestamps(session_id)
        if _updated:
            return max(0.0, _time.time() - _updated)
    except Exception:  # noqa: BLE001
        pass
    return None


def _persist_user_message(req: TurnRequest, pre_turn_history: list[Any]) -> None:
    """Eagerly persist the prompt so a crash before the first delta loses nothing.

    Multipart content when attachments ride along.
    """
    try:
        from ...agent.llm import ChatMessage as _CM
        from ...agent.llm import Role as _R

        if req.attachment_parts:
            from ...agent.llm import ContentPart as _CP

            user_content: Any = (
                [_CP(kind="text", text=req.message)] if req.message else []
            ) + req.attachment_parts
            user_msg = _CM(role=_R.USER, content=user_content)
        else:
            user_msg = _CM(role=_R.USER, content=req.message)
        req.store.replace_history(
            req.session.id,
            pre_turn_history + [user_msg],
            origins=[None] * len(pre_turn_history) + [req.origin],
        )
    except Exception:
        log.exception("pre-turn user message persist failed")


def _start_autotitle(req: TurnRequest, pre_turn_history: list[Any]) -> None:
    """LLM autotitle on the first user turn, concurrent with the loop."""
    if pre_turn_history or getattr(req.agent, "_provider_registry", None) is None:
        return
    import asyncio

    from ..routes.chat_stream_helpers import maybe_autotitle_via_llm

    asyncio.create_task(
        maybe_autotitle_via_llm(
            store=req.store,
            agent=req.agent,
            session_id=req.session.id,
            # Group/topic turns prefix the sender ("From Alice (@a):\n\n…")
            # for the agent; the title should describe the message, not
            # the sender — callers can pass the un-prefixed text.
            user_message=req.autotitle_message if req.autotitle_message else req.message,
        )
    )


def _record_input_mode(store: SessionStore, session_id: str, is_voice: bool) -> None:
    mode = "voice" if is_voice else "text"
    store._latest_input_mode = getattr(store, "_latest_input_mode", {})  # type: ignore[attr-defined]
    store._latest_input_mode[session_id] = mode  # type: ignore[attr-defined]
    store._last_global_input_mode = mode  # type: ignore[attr-defined]


def _select_model(
    req: TurnRequest, history_length: int
) -> tuple[str, TurnRoutingResult | None]:
    """Model routing through the single chokepoint (routing/pipeline.py).

    Shared with the web /chat/stream route. Manual mode is a no-op; any error
    fails open to the incoming model_id. The decision rides turn_started.
    """
    try:
        result = select_turn_model(
            message=req.message,
            session_id=req.session.id,
            project_id=getattr(req.session, "project_id", None),
            attachment_parts=req.attachment_parts,
            history_length=history_length,
            surface=req.origin,
            model_id=req.model_id or "",
            agent=req.agent,
        )
        return result.model_id, result
    except Exception:
        log.debug("Model routing failed, using default model", exc_info=True)
        return req.model_id, None


async def _team_auto_route(
    req: TurnRequest, pre_turn_history: list[Any]
) -> tuple[str, list[str]]:
    """Team auto-router (mode="auto"): ``(message_prefix, extra_pass_messages)``.

    Routes a no-mention message to the most relevant member via fastembed
    cosine similarity (local CPU, ~15-30 ms). Fails open → lead answers.
    Runs before runner creation so the modified message enters the turn.
    """
    store, session = req.store, req.session
    prefix = ""
    extra_passes: list[str] = []
    try:
        team = store.get_team(session.id)
        if team and team.get("mode") == "auto":
            recent: list[str] = []
            for m in reversed(pre_turn_history[-RECENT_LINES * 2 :]):
                c = getattr(m, "content", m) if not isinstance(m, str) else m
                if isinstance(c, str) and c.strip():
                    recent.append(c.strip())
                if len(recent) >= RECENT_LINES:
                    break
            recent = list(reversed(recent))

            decision, handles = await route_team_decision(
                team=team,
                message=req.message,
                recent_lines=recent,
                project_store=ProjectStore(store._db_path),
            )
            if decision.mode == "single" and decision.chosen:
                handle = handles.get(decision.chosen, "")
                if handle and decision.chosen != getattr(session, "project_id", None):
                    prefix = f"{TEAM_MARKER}@{handle}\n"
            elif decision.mode == "several" and decision.several:
                second = handles.get(decision.several[1], "")
                if second:
                    extra_passes = [f"{TEAM_MARKER}@{second}"]
    except Exception:
        log.debug("team auto-router failed", exc_info=True)
    return prefix, extra_passes


def _enqueue_team_followups(
    req: TurnRequest, runner: ChatTurnRunner, extra_passes: list[str]
) -> None:
    """Team (group chat) round passes — same as the web route.

    Queues a synthetic mention pass per non-lead member so each answers in
    turn. Chain-only: each pass is its own turn, never a mid-turn injection.
    Also handles mode="auto" + several → pass to the second member.
    """
    store, sid = req.store, req.session.id
    try:
        team = store.get_team(sid)
        followups = list(
            team_followup_messages(
                team, req.message, project_store=ProjectStore(store._db_path)
            )
        )
        for follow in [*followups, *extra_passes]:
            qid = runner.enqueue(follow, origin="team", chain_only=True)
            if qid:
                store.publish(sid, SessionEvent(kind="user_enqueued", data={
                    "type": "user_enqueued",
                    "qid": qid,
                    "text": follow.replace(TEAM_MARKER, "").strip(),
                    "session_id": sid,
                }))
    except Exception:
        log.debug("team followup enqueue failed", exc_info=True)


def _early_refusal(req: TurnRequest) -> LaunchOutcome | None:
    """Parked-form guard — an unanswered form owns this session."""
    if req.store.list_pending_for_session(req.session.id, kind="form"):
        return LaunchOutcome(
            error=(
                "This chat is waiting for a parked form to be answered "
                "(reply to the form prompt, answer it in the Nexus UI, "
                "or use /new to start another chat)."
            ),
            session_id=req.session.id,
        )
    return None


def _too_long_outcome(message: str, session_id: str) -> LaunchOutcome:
    return LaunchOutcome(
        error=(
            f"Message too long ({len(message):,} characters). "
            f"Maximum is {_MAX_MESSAGE_CHARS:,} characters."
        ),
        session_id=session_id,
    )


def _resolve_reasoning(req: TurnRequest) -> str | None:
    """Turn without a client (calendar, kanban, delegate, dispatch) inherits
    the reasoning level the user last requested in this conversation."""
    if req.reasoning is not None:
        return req.reasoning
    from ...agent.llm.reasoning_ctx import recall_reasoning

    return recall_reasoning(req.session.id)


def _context_error_outcome(ctx_err: dict[str, Any], session_id: str) -> LaunchOutcome:
    # Non-HTTP gateways only render ``error`` as text, so fold the
    # actionable part of the structured payload into the message —
    # otherwise the caller is told the chat is too large with no hint
    # that /compact exists.
    detail = ctx_err["detail"]
    if "compact_history" in (ctx_err.get("actions") or []):
        detail += " Use /compact to shrink this chat, or /new to start a fresh one."
    return LaunchOutcome(error=detail, error_payload=ctx_err, session_id=session_id)


def _start_runner(
    req: TurnRequest,
    pre_turn_history: list[Any],
    model_id: str,
    routing_result: TurnRoutingResult | None,
    turn_job_id: str,
    message_prefix: str,
    publish_job_event: Callable[[str, dict], None],
) -> ChatTurnRunner | None:
    """Build and start the detached runner; ``None`` if the session began clearing."""
    from .chat_turn_runner import ChatTurnRunner, SessionClearingError

    session = req.session
    runner = ChatTurnRunner(
        agent=req.agent,
        store=req.store,
        session_id=session.id,
        message=message_prefix + req.message,
        reasoning=_resolve_reasoning(req),
        context=session.context or "",
        model_id=model_id,
        pre_turn_history=pre_turn_history,
        attachment_parts=req.attachment_parts,
        resume_working_messages=None,
        tracker=req.tracker,
        turn_job_id=turn_job_id,
        publish_job_event=publish_job_event,
        is_voice=req.is_voice,
        origin=req.origin,
        routing=(routing_result.as_event_payload() if routing_result else None),
    )
    try:
        runner.start()
    except SessionClearingError:
        try:
            req.tracker.done(turn_job_id, publish_fn=publish_job_event)
        except Exception:  # noqa: BLE001
            pass
        return None
    return runner


async def _run_launch(req: TurnRequest) -> LaunchOutcome:
    from .chat_turn_runner import get_running_turn, is_clearing

    session, store, tracker = req.session, req.store, req.tracker
    # Session being rotated (clear-context): same refusal semantics as a
    # turn in progress — nothing is persisted.
    if is_clearing(session.id):
        return _clearing_outcome(session.id)

    _enqueue_capability_probe(req.model_id, req.attachment_parts)
    publish_job_event = req.publish_job_event or _default_publish_job_event(store)

    refusal = _early_refusal(req)
    if refusal is not None:
        return refusal

    # Active-turn queueing — never start a parallel loop on one session.
    active = get_running_turn(session.id)
    if active is not None:
        qid = active.enqueue(req.message, origin=req.origin, chain_only=req.chain_only)
        if qid is not None:
            return LaunchOutcome(runner=active, queued=True, session_id=session.id)
        # Runner finalized between check and enqueue — fall through.

    if len(req.message or "") > _MAX_MESSAGE_CHARS:
        return _too_long_outcome(req.message, session.id)

    pre_turn_history, ctx_err = await precheck_context_window(
        list(session.history),
        req.message,
        req.model_id,
        provider=getattr(req.agent, "_nexus_provider", None),
        session_id=session.id,
        attachment_parts=req.attachment_parts,
        idle_seconds=_idle_seconds(store, session.id),
    )
    if ctx_err is not None:
        return _context_error_outcome(ctx_err, session.id)

    _persist_user_message(req, pre_turn_history)
    _start_autotitle(req, pre_turn_history)
    _record_input_mode(store, session.id, req.is_voice)
    model_id, routing_result = _select_model(req, len(pre_turn_history))

    turn_job_id = tracker.start(
        type="chat_turn",
        label=req.message[:80] if req.message else "Turn",
        session_id=session.id,
        publish_fn=publish_job_event,
    )
    store.clear_replay(session.id)

    auto_prefix, auto_extra_passes = await _team_auto_route(req, pre_turn_history)

    runner = _start_runner(
        req, pre_turn_history, model_id, routing_result, turn_job_id,
        auto_prefix, publish_job_event,
    )
    if runner is None:
        # clear-context started between the check and the start.
        return _clearing_outcome(session.id)

    _enqueue_team_followups(req, runner, auto_extra_passes)
    return LaunchOutcome(runner=runner, session_id=session.id, pre_turn_history=pre_turn_history)


async def launch_turn(
    *,
    agent: Agent,
    store: SessionStore,
    tracker: JobTracker,
    session: Any,
    message: str,
    model_id: str = "",
    attachment_parts: list[Any] | None = None,
    publish_job_event: Callable[[str, dict], None] | None = None,
    is_voice: bool = False,
    autotitle_message: str | None = None,
    origin: str = "web",
    chain_only: bool = False,
    reasoning: str | None = None,
) -> LaunchOutcome:
    """Run one chat turn on ``session`` outside of HTTP.

    Mirrors the /chat/stream route's pre-turn pipeline; see module docstring.
    ``chain_only`` marks the message as a team/cascade pass when the session
    already has a running turn (its own turn, never a mid-turn injection).
    Backward-compatible keyword entry point over :class:`TurnRequest`.
    """
    return await _run_launch(TurnRequest(
        agent=agent,
        store=store,
        tracker=tracker,
        session=session,
        message=message,
        model_id=model_id,
        attachment_parts=attachment_parts,
        publish_job_event=publish_job_event,
        is_voice=is_voice,
        autotitle_message=autotitle_message,
        origin=origin,
        chain_only=chain_only,
        reasoning=reasoning,
    ))
