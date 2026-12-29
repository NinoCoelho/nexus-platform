# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared background agent-turn runner.

Encapsulates the common pattern shared by vault dispatch, skill wizard
builds, and dashboard operations:

1. Set ``CURRENT_SESSION_ID`` context var
2. Load / create session, snapshot pre-turn history
3. Persist pre-turn user message
4. Stream agent turn, accumulating text + tool calls
5. On ``done``: capture final messages, bump usage
6. On crash: mark failed
7. Persist final history or partial-turn record
8. Reset context var
9. Return a ``TurnResult`` summary

Also provides :func:`publish_terminal_event`, a small helper that inspects
a ``TurnResult`` and publishes a ``SessionEvent`` (default kind
``"op_done"``) so callers don't have to repeat the outcome→event dance.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ...agent.context import (
    ALLOWED_TOOLS,
    CURRENT_SESSION_ID,
    TURN_MAX_ITERATIONS,
    UNATTENDED,
    allowed_tools_for_context,
)
from ...agent.llm.reasoning_ctx import CURRENT_REASONING, normalize_reasoning
from ..job_tracker import track_job

#: Longest label the running-tasks indicator shows without truncating oddly.
_LABEL_MAX = 60


def _job_label_from(seed: str) -> str:
    """A one-line job label from a seed message (which may be long/multiline)."""
    first = (seed or "").strip().splitlines()[0].strip() if (seed or "").strip() else ""
    if not first:
        return "background turn"
    return first if len(first) <= _LABEL_MAX else first[: _LABEL_MAX - 1] + "…"

DEFAULT_BACKGROUND_REASONING = "medium"


def _effective_reasoning(requested: str | None) -> str | None:
    """Explicit level > ``[agent].background_reasoning`` > ``medium``.

    ``"auto"`` is a real choice (gateway/model default) and is passed through.
    """
    level = normalize_reasoning(requested)
    if level:
        return level
    try:
        from ...config_file import load_cached

        level = normalize_reasoning(getattr(load_cached().agent, "background_reasoning", ""))
    except Exception:  # noqa: BLE001 — config trouble must not fail the turn
        level = None
    return level or DEFAULT_BACKGROUND_REASONING


if TYPE_CHECKING:
    from ...agent.loop import Agent
    from ..session_store import SessionStore

log = logging.getLogger(__name__)

# Sessions with a background turn in flight (count: two may overlap). Like a chat turn, it
# rewrites the history when it ends, so nobody else may write to the session meanwhile.
_running: Counter[str] = Counter()
_started: dict[str, float] = {}


def is_running(session_id: str) -> bool:
    return _running[session_id] > 0


def started_at(session_id: str) -> float:
    """When the run in flight began — sessions are reused across runs, per-run limits are not."""
    return _started.get(session_id, 0.0)


@dataclass
class TurnResult:
    status: str
    final_messages: list[Any] | None = None
    accumulated_text: str = ""
    accumulated_tools: list[dict[str, Any]] = field(default_factory=list)
    # Provider-reported usage for the turn (input/output tokens, iterations,
    # cache hits). Exposed so recurring background work can report its own
    # cost — the coordinator sweep had no token visibility at all.
    usage: dict[str, Any] = field(default_factory=dict)
    # True when the run stopped on the iteration budget. A truncated agent
    # must not look finished, so ``status`` becomes "failed" and
    # ``error_note`` says why.
    limit_reached: bool = False
    # The tool-result budget ran out, so the agent was told to stop calling tools.
    tool_budget_exhausted: bool = False
    error_note: str = ""
    # Why a failed run failed: "iteration_limit" | "exception" | "incomplete"
    # (stream ended without a ``done``). Empty on success. Lets callers (the
    # kanban auto-retry) tell resumable failures apart.
    error_kind: str = ""

    def final_reply(self) -> str:
        """The last assistant message, falling back to the streamed text.

        ``accumulated_text`` concatenates deltas from *every* loop iteration,
        so on a multi-step turn it includes intermediate narration ("Let me
        check the projects...") ahead of the real answer. Callers that publish
        the reply want only the final message.
        """
        for msg in reversed(self.final_messages or []):
            role = getattr(getattr(msg, "role", None), "value", None) or getattr(
                msg, "role", None
            )
            if str(role).lower() != "assistant":
                continue
            content = getattr(msg, "content", None)
            if isinstance(content, str) and content.strip():
                return content.strip()
        return self.accumulated_text.strip()


_NOTIFY_MODEL_ERRORS = frozenset({"workflow", "heartbeat", "vault_dispatch"})


def _notify_model_error(session: Any, session_id: str, job_type: str, job_label: str | None, reason: str) -> None:
    from .bot_messages import get_service

    svc = get_service()
    if svc is None:
        return
    try:
        svc.deliver_failure(
            what=job_label or job_type, reason=reason, run_session=session_id,
            project_id=getattr(session, "project_id", None),
            dedupe_key=f"model:{session_id}", since=started_at(session_id),
        )
    except Exception:  # noqa: BLE001 — a notice never breaks the run
        log.exception("background turn: model error notice failed")


async def run_background_turn(
    *,
    session_id: str,
    seed_message: str,
    agent_: Agent,
    store: SessionStore,
    model_id: str | None = None,
    partial_status_note: str = "background_interrupted",
    history_override: list[Any] | None = None,
    ephemeral: bool = False,
    job_type: str = "background_turn",
    job_label: str | None = None,
    max_iterations: int | None = None,
    reasoning: str | None = None,
) -> TurnResult:
    """Run one agent turn outside a request, streaming into a ``TurnResult``.

    ``history_override`` replaces the session's stored history for this turn
    (pass ``[]`` to run on a fresh context). ``ephemeral=True`` additionally
    skips every write back to the session: the seed message, the final
    history, and the partial-turn fallback.

    Both default to the historical behaviour, so the vault-dispatch, skill-
    wizard and dashboard callers are unaffected. They exist for the
    coordinator sweep, which is a recurring read-only digest: persisting its
    transcript meant each sweep re-sent every previous sweep's prompt, tool
    calls and tool results, so the cost grew with the number of sweeps ever
    run. Usage is still recorded in both modes, so the cost stays visible.

    Every turn registers with the process-wide ``JobTracker`` for its duration,
    so work the user did not start — a coordinator sweep, a calendar fire, a
    kanban lane auto-run — shows up in the running-tasks indicator and can be
    killed there. Registering here rather than at each of the six-plus call
    sites means new callers are covered without remembering to. ``job_type``
    and ``job_label`` let a caller say what the work *is*; the default label
    falls back to the seed message, trimmed.

    ``reasoning`` is the level sent to the gateway for every LLM call of the turn
    (``off|low|medium|high|max|auto``). Nobody is there to pick one, so it defaults
    to ``[agent].background_reasoning`` (``medium``): leaving it unset reaches the
    gateway as "auto" and the model's own default, which makes some models loop on
    tool calls.
    """
    token = CURRENT_SESSION_ID.set(session_id)
    reasoning_token = CURRENT_REASONING.set(_effective_reasoning(reasoning))
    unattended_token = UNATTENDED.set(True)
    budget_token = TURN_MAX_ITERATIONS.set(max_iterations)
    # Entered here and released in the outer `finally`, alongside the context
    # var, so the two process-wide registrations share one lifetime.
    job = track_job(
        type=job_type,
        label=job_label or _job_label_from(seed_message),
        session_id=session_id,
    )
    job.__enter__()
    if not _running[session_id]:
        _started[session_id] = time.time()
    _running[session_id] += 1
    allowed_token = None
    try:
        session = store.get_or_create(session_id)
        allowed_token = ALLOWED_TOOLS.set(allowed_tools_for_context(session.context))
        pre_turn = list(session.history)
        turn_history = pre_turn if history_override is None else list(history_override)
        if not ephemeral:
            try:
                from ...agent.llm import ChatMessage as _CM, Role as _R

                store.replace_history(
                    session_id,
                    pre_turn + [_CM(role=_R.USER, content=seed_message)],
                )
            except Exception:
                log.exception("background turn: pre-turn persist failed")

        result = TurnResult(status="done")
        model_error = ""
        try:
            async for event in agent_.run_turn_stream(
                seed_message,
                history=turn_history,
                context=session.context,
                session_id=session_id,
                model_id=model_id or None,
            ):
                etype = event.get("type")
                if etype == "delta":
                    result.accumulated_text += event.get("text", "")
                elif etype in ("tool_exec_start", "tool_exec_result"):
                    if etype == "tool_exec_start":
                        result.accumulated_tools.append({
                            "name": event.get("name", ""),
                            "args": event.get("args"),
                            "status": "pending",
                        })
                    else:
                        for t in reversed(result.accumulated_tools):
                            if (
                                t.get("name") == event.get("name")
                                and t.get("status") == "pending"
                            ):
                                t["status"] = "done"
                                t["result_preview"] = event.get("result_preview")
                                t["result"] = event.get("result")
                                break
                elif etype == "error":
                    model_error = str(event.get("detail") or event.get("reason") or "model error")
                elif etype == "limit_reached":
                    result.limit_reached = True
                    result.error_kind = "iteration_limit"
                    result.error_note = (
                        f"iteration limit reached after {event.get('iterations', 0)} "
                        "iterations; the run was cut short"
                    )
                elif etype == "done":
                    result.final_messages = event.get("messages")
                    result.tool_budget_exhausted = bool(event.get("tool_budget_exhausted"))
                    usage = event.get("usage") or {}
                    result.usage = {
                        **usage,
                        "iterations": event.get("iterations", 0),
                    }
                    try:
                        store.bump_usage(
                            session_id,
                            model=usage.get("model"),
                            input_tokens=int(usage.get("input_tokens") or 0),
                            output_tokens=int(usage.get("output_tokens") or 0),
                            tool_calls=int(usage.get("tool_calls") or 0),
                        )
                    except Exception:
                        log.exception("background turn: bump_usage failed")
            result.status = (
                "done"
                if result.final_messages is not None and not result.limit_reached
                else "failed"
            )
            if result.status == "failed" and not result.error_kind:
                result.error_kind = "incomplete"
                result.error_note = "the run ended without finishing"
        except Exception as exc:
            log.exception("background turn: agent loop crashed")
            result.status = "failed"
            result.error_kind = "exception"
            result.error_note = f"agent loop crashed: {type(exc).__name__}: {exc}"[:300]
        finally:
            if ephemeral:
                pass  # nothing is written back — see the docstring
            elif result.final_messages is not None:
                try:
                    store.replace_history(session_id, result.final_messages)
                except Exception:
                    log.exception("background turn: final persist failed")
            else:
                try:
                    store.persist_partial_turn(
                        session_id,
                        base_history=pre_turn,
                        user_message=seed_message,
                        assistant_text=result.accumulated_text,
                        tool_calls=result.accumulated_tools,
                        status_note=partial_status_note,
                    )
                except Exception:
                    log.exception("background turn: partial persist failed")
        # A model error still ends the turn as "done": with nothing to show, the run
        # did not do its job and the user has to hear about it.
        if model_error and job_type in _NOTIFY_MODEL_ERRORS and not result.final_reply():
            _notify_model_error(session, session_id, job_type, job_label, model_error)
        return result
    finally:
        _running[session_id] -= 1
        if _running[session_id] <= 0:
            del _running[session_id]
            _started.pop(session_id, None)
        if allowed_token is not None:
            ALLOWED_TOOLS.reset(allowed_token)
        TURN_MAX_ITERATIONS.reset(budget_token)
        UNATTENDED.reset(unattended_token)
        CURRENT_REASONING.reset(reasoning_token)
        CURRENT_SESSION_ID.reset(token)
        job.__exit__(None, None, None)


async def publish_terminal_event(
    *,
    session_id: str,
    result: TurnResult,
    store: SessionStore,
    event_kind: str = "op_done",
) -> dict:
    from ..events import SessionEvent

    error_msg: str | None = None
    if result.status == "failed":
        error_msg = (
            result.error_note
            or result.accumulated_text[:200]
            or "Action did not complete."
        )
    try:
        store.publish(
            session_id,
            SessionEvent(
                kind=event_kind,
                data={"status": result.status, "error": error_msg},
            ),
        )
    except Exception:
        log.exception("terminal event publish failed")
    return {"status": result.status, "error": error_msg}
