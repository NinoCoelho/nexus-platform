# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Background-turn helper for vault_dispatch.

Extracted from vault_dispatch.py to keep that module under 300 LOC.
The public entry point is :func:`run_background_agent_turn`; called
only from vault_dispatch._dispatch_impl.
"""

from __future__ import annotations

import asyncio
import time
import logging
from typing import TYPE_CHECKING

from ...agent.context import DISPATCH_CHAIN
from ..services.background_turn import run_background_turn

if TYPE_CHECKING:
    from ...agent.loop import Agent
    from ..session_store import SessionStore

log = logging.getLogger(__name__)

MAX_FOLLOW_UP_DEPTH = 5

# Failures an automatic "continue" can plausibly fix. A deliberate cancel is
# never retried (it never reaches this code: it raises CancelledError).
RETRYABLE_ERRORS = frozenset({"iteration_limit", "exception", "incomplete"})

_RETRY_REASONS = {
    "iteration_limit": "you ran out of iterations for a single run",
    "exception": "an internal error interrupted the run",
    "incomplete": "the run ended before you finished",
}


def compose_continue_prompt(error_kind: str = "") -> str:
    """The instruction injected into the card's session to resume a run."""
    reason = _RETRY_REASONS.get(error_kind, "the run was interrupted")
    return (
        f"Continue from where you left off: {reason}. Review what is already "
        "done in this conversation (do not redo finished steps) and complete "
        "the task. If part of it is already complete, say so and finish."
    )


def card_run_limits(agent_: "Agent", card_path: str) -> tuple[int, int | None]:
    """Effective ``(max_retries, max_iterations)`` for a card run.

    Board frontmatter overrides the global ``agent.card_*`` settings.
    """
    agent_cfg = getattr(getattr(agent_, "_nexus_cfg", None), "agent", None)
    retries = int(getattr(agent_cfg, "card_max_retries", 3) or 0)
    iterations: int | None = int(getattr(agent_cfg, "card_max_iterations", 0) or 0) or None
    try:
        from ... import vault_kanban

        board = vault_kanban.read_board(card_path)
        if board.card_max_retries is not None:
            retries = board.card_max_retries
        if board.card_max_iterations is not None:
            iterations = board.card_max_iterations
    except Exception:
        log.exception("card limits: could not read board overrides")
    return retries, iterations


async def run_background_agent_turn(
    *,
    session_id: str,
    seed_message: str,
    card_path: str,
    card_id: str,
    agent_: "Agent",
    store: "SessionStore",
    model_id: str | None = None,
    entity_kind: str = "card",
    occurrence_start: str | None = None,
    start_retries: int = 0,
) -> None:
    """Run one agent turn to completion, publishing events via the trace bus
    and updating the entity's status (done/failed) when finished.

    ``entity_kind`` selects which vault module owns the linked entity. Defaults
    to ``"card"`` (kanban) for back-compat; pass ``"event"`` to dispatch a
    calendar event, or ``"none"`` for ephemeral runs (e.g. dashboard
    operations) that have no on-disk entity to status-stamp.
    ``card_path``/``card_id`` are the entity's vault path and id regardless of
    kind (ignored when ``entity_kind="none"``).

    For kanban cards: when the agent moves the card during this turn into a
    *different* lane that has a prompt configured, a follow-up turn is run on
    the *same session* using that lane's prompt. This gives the agent's own
    moves the same auto-run behavior as a UI drag-drop, but without losing the
    conversation history. Bounded by ``MAX_FOLLOW_UP_DEPTH``.
    """
    starting_lane_id: str | None = None
    if entity_kind == "card":
        starting_lane_id = _read_card_lane(card_path, card_id)

    max_retries, card_iterations = (
        card_run_limits(agent_, card_path) if entity_kind == "card" else (0, None)
    )

    async def _turn(message: str, label: str):
        return await run_background_turn(
            session_id=session_id,
            seed_message=message,
            agent_=agent_,
            store=store,
            model_id=model_id,
            partial_status_note="background_interrupted",
            job_type="vault_dispatch",
            job_label=label,
            max_iterations=card_iterations,
        )

    run_started = time.time()
    chain_token = DISPATCH_CHAIN.set(DISPATCH_CHAIN.get() + (card_id,))
    try:
        result = await _turn(seed_message, f"Auto-run: {entity_kind or 'vault'}")
        attempt = start_retries
        # Automatic retry: resume the same session with a "continue" message
        # while the failure is resumable and the budget is not spent. The card
        # stays "running" (with ``retries`` bumped) so the UI shows progress.
        while (
            entity_kind == "card"
            and result.status == "failed"
            and result.error_kind in RETRYABLE_ERRORS
            and attempt < max_retries
        ):
            attempt += 1
            log.info(
                "card %s: auto-retry %d/%d after %s",
                card_id, attempt, max_retries, result.error_kind,
            )
            try:
                from ... import vault_kanban

                vault_kanban.update_card(
                    card_path, card_id,
                    {"status": "running", "retries": attempt, "error": result.error_kind},
                )
            except Exception:
                log.exception("auto-retry: could not stamp card %s", card_id)
            await asyncio.sleep(min(2 ** attempt, 15))
            result = await _turn(
                compose_continue_prompt(result.error_kind),
                f"Auto-retry {attempt}/{max_retries}: card",
            )
        new_status = result.status
        if new_status == "failed" and entity_kind != "none":
            _notify_failure(
                store, session_id, entity_kind, card_path, card_id, result.error_note, run_started,
            )

        try:
            if entity_kind == "none":
                pass
            elif entity_kind == "event":
                from ... import vault_calendar

                cal = vault_calendar.read_calendar(card_path)
                found = vault_calendar.find_event(cal, card_id)
                if found and found[0].has_fire_window:
                    pass
                elif found and found[0].rrule:
                    if new_status == "done" and occurrence_start:
                        vault_calendar.update_event(
                            card_path,
                            card_id,
                            {"complete_occurrence": occurrence_start},
                        )
                else:
                    vault_calendar.update_event(
                        card_path, card_id, {"status": new_status}
                    )
            else:
                from ... import vault_kanban

                vault_kanban.update_card(
                    card_path, card_id,
                    {
                        "status": new_status,
                        "retries": attempt,
                        "error": result.error_kind if new_status == "failed" else None,
                    },
                )
        except Exception:
            log.exception("background dispatch: %s status update failed", entity_kind)

        if entity_kind == "card" and starting_lane_id is not None:
            try:
                await _maybe_follow_up_after_move(
                    session_id=session_id,
                    card_path=card_path,
                    card_id=card_id,
                    starting_lane_id=starting_lane_id,
                    agent_=agent_,
                    store=store,
                )
            except Exception:
                log.exception("background dispatch: follow-up turn failed")
    finally:
        DISPATCH_CHAIN.reset(chain_token)


def _notify_failure(
    store: "SessionStore", session_id: str, entity_kind: str, path: str, item_id: str, reason: str,
    since: float,
) -> None:
    """Tell the user a card/event run broke (retries already spent). Best-effort."""
    from ..services.bot_messages import get_service

    svc = get_service()
    if svc is None:
        return
    try:
        session = store.get(session_id)
        svc.deliver_failure(
            what=(session.title if session else "") or item_id, reason=reason,
            run_session=session_id, project_id=session.project_id if session else None,
            dedupe_key=f"failure:{entity_kind}:{path}:{item_id}", since=since,
        )
    except Exception:
        log.exception("background dispatch: failure notice not queued")


def _read_card_lane(card_path: str, card_id: str) -> str | None:
    try:
        from ... import vault_kanban
        from ...vault_kanban.cards import _find_card

        board = vault_kanban.read_board(card_path)
        found = _find_card(board, card_id)
        return found[0].id if found else None
    except Exception:
        log.exception("follow-up: could not snapshot card lane")
        return None


async def _maybe_follow_up_after_move(
    *,
    session_id: str,
    card_path: str,
    card_id: str,
    starting_lane_id: str,
    agent_: "Agent",
    store: "SessionStore",
) -> None:
    chain = DISPATCH_CHAIN.get()
    if len(chain) >= MAX_FOLLOW_UP_DEPTH:
        log.info(
            "follow-up: depth limit reached (%d) for card %s, chain=%s",
            MAX_FOLLOW_UP_DEPTH,
            card_id,
            chain,
        )
        return

    from ... import vault_kanban
    from ...vault_kanban.cards import _find_card

    board = vault_kanban.read_board(card_path)
    found = _find_card(board, card_id)
    if found is None:
        return
    final_lane, card, _ = found
    if final_lane.id == starting_lane_id or not final_lane.prompt:
        return

    from .vault_dispatch import _compose_card_context_seed, _resolve_dispatch_model

    log.info(
        "follow-up: card %s moved %s -> %s during turn, running lane prompt on session %s",
        card_id,
        starting_lane_id,
        final_lane.id,
        session_id,
    )

    seed = _compose_card_context_seed(
        lane_prompt=final_lane.prompt,
        path=card_path,
        card_title=card.title,
        card_id=card.id,
        card_body=card.body,
        current_lane_id=final_lane.id,
        current_lane_title=final_lane.title,
        lanes=[(ln.id, ln.title) for ln in board.lanes],
    )
    try:
        vault_kanban.update_card(card_path, card_id, {"status": "running"})
    except Exception:
        log.exception("follow-up: could not mark card running")

    follow_up_model = _resolve_dispatch_model(final_lane.model, agent_)
    await run_background_agent_turn(
        session_id=session_id,
        seed_message=seed,
        card_path=card_path,
        card_id=card_id,
        agent_=agent_,
        store=store,
        model_id=follow_up_model,
        entity_kind="card",
    )


async def continue_card(
    *,
    path: str,
    card_id: str,
    a: "Agent",
    store: "SessionStore",
) -> dict:
    """Manual "continue": resume a card's existing session with a continue
    message and a fresh retry budget. Raises ValueError/KeyError/FileNotFoundError
    like ``_dispatch_impl`` so the route can translate them."""
    from ... import vault_kanban
    from ...vault_kanban.cards import _find_card
    from ..kanban_queue import get_queue
    from .vault_dispatch import _resolve_dispatch_model

    board = vault_kanban.read_board(path)
    found = _find_card(board, card_id)
    if found is None:
        raise KeyError(f"card {card_id!r} not found")
    lane, card, _ = found
    if card.status == "running":
        raise ValueError("card is already running")
    if not card.session_id:
        raise ValueError("card has no session to continue; use restart")
    session_id = card.session_id
    seed = compose_continue_prompt(card.error or "")
    model = _resolve_dispatch_model(lane.model, a)
    vault_kanban.update_card(
        path, card_id, {"status": "running", "retries": 0, "error": None},
    )

    async def _bg_turn() -> None:
        await run_background_agent_turn(
            session_id=session_id,
            seed_message=seed,
            card_path=path,
            card_id=card_id,
            agent_=a,
            store=store,
            model_id=model,
            entity_kind="card",
        )

    get_queue().submit(path, card_id, _bg_turn)
    return {
        "session_id": session_id,
        "seed_message": seed,
        "path": path,
        "card_id": card_id,
        "mode": "continue",
        "model": model,
    }
