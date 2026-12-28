# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Per-turn contextual state carried through the agent loop.

The `Agent` itself is session-agnostic — it runs a turn against any
message with any history, and doesn't know which `/chat` session
triggered the call. Tools that *do* need that routing information
(currently `ask_user`, `terminal`, and HITL credential prompts)
read it from a `ContextVar` that the server sets at the entry to
each `/chat` call.

``CURRENT_SESSION_ID`` is re-exported from :mod:`loom.hitl.broker`
so that nexus and any loom-native tool (e.g. ``loom.tools.terminal``)
share the same ContextVar object — setting it once in the chat
handler is visible to both sides without double-set ceremony.

Default is None: tests that call `run_turn` without going through
the server don't set it and don't invoke HITL tools. Handlers that
read it must handle the None case with a clear error rather than
crashing.
"""

from __future__ import annotations

from contextvars import ContextVar

from loom.context import (  # noqa: F401 — re-export
    CURRENT_SESSION_ID,
    SUBAGENT_DEPTH,
)

try:
    from loom.context import CURRENT_USER_ID as CURRENT_USER_ID
except ImportError:
    from contextvars import ContextVar
    CURRENT_USER_ID: ContextVar[str | None] = ContextVar(
        "loom_current_user_id", default=None,
    )

# True while a turn runs with no human at the keyboard (kanban lane auto-run,
# calendar fire, dashboard operation, coordinator sweep). Set by
# ``run_background_turn``; task-local like CURRENT_SESSION_ID so a concurrent
# interactive chat is never affected. Drives the separate "scheduled" YOLO
# flag and makes ``ask_user`` fail fast instead of waiting for nobody.
UNATTENDED: ContextVar[bool] = ContextVar("nexus_unattended", default=False)

# Extra request fields for the current turn's LLM calls (e.g. ``{"reasoning_effort": "low"}`` for
# voice calls). Task-local like the others. OpenAI-compatible provider only; a 400 drops them and
# retries plain, so a model that rejects the field still answers.
LLM_EXTRA_PAYLOAD: ContextVar[dict | None] = ContextVar("nexus_llm_extra_payload", default=None)

# Total iteration budget for the current unattended turn (``None`` → use
# ``agent.max_iterations_scheduled``). Set by ``run_background_turn``.
TURN_MAX_ITERATIONS: ContextVar[int | None] = ContextVar(
    "nexus_turn_max_iterations", default=None,
)

# The model explicitly chosen for the CURRENT turn (UI picker / caller).
# The Agent singleton is shared by every chat session, so this must live in
# task-local context, never on the instance: a second turn launched while
# another is mid-loop would otherwise hijack the running turn's model at the
# next ``choose_model`` evaluation (observed 2026-11-21: a master-chat turn
# running on glm silently switched to an LM Studio model mid-turn because a
# concurrent session's launch overwrote the shared attribute). ``_UNSET``
# distinguishes "this task never chose a model" (fall back to instance state)
# from "this turn explicitly runs on the default" (None must win).
_UNSET_CHOSEN_MODEL = object()
CHOSEN_MODEL: ContextVar[object] = ContextVar(
    "nexus_chosen_model", default=_UNSET_CHOSEN_MODEL,
)


def current_chosen_model(fallback: str | None = None) -> str | None:
    """The turn's explicitly chosen model, or ``fallback`` when unset here."""
    value = CHOSEN_MODEL.get()
    if value is _UNSET_CHOSEN_MODEL:
        return fallback
    return value  # type: ignore[return-value]


def set_chosen_model(model_id: str | None) -> None:
    """Record the calling task's turn model (call at every turn entry)."""
    CHOSEN_MODEL.set(model_id)


# Per-turn compaction-round counter (see compactor.CompactionLoopGuardError).
# Task-local like CHOSEN_MODEL: the compactor is one shared instance, so a
# dict keyed by session id would leak across turns; a list handed out at turn
# entry keeps each turn's count isolated. ``reset_turn_compaction_rounds`` is
# called at the turn entries; readers create lazily so bare call paths
# (tests, sub-agents) still work.
_COMPACTION_ROUNDS: ContextVar[object] = ContextVar(
    "nexus_compaction_rounds", default=None,
)


def turn_compaction_rounds() -> list[int]:
    """The calling task's compaction-round counter (``[count]``, mutable)."""
    value = _COMPACTION_ROUNDS.get()
    if not isinstance(value, list):
        value = [0]
        _COMPACTION_ROUNDS.set(value)
    return value


def reset_turn_compaction_rounds() -> None:
    """Start a fresh compaction-round budget (call at every turn entry)."""
    _COMPACTION_ROUNDS.set([0])


# Per-turn context-overflow rescue counter. Same list-in-a-ContextVar shape as
# the compaction rounds above, and for the same reason: the rescue is driven
# from the shared Agent, so the budget has to be task-local. Deliberately NOT
# built on RetryManager — that counter is zeroed by ``reset_all()`` on every
# forward step, so a turn making progress could rescue without limit.
_OVERFLOW_RESCUES: ContextVar[object] = ContextVar(
    "nexus_overflow_rescues", default=None,
)


def turn_overflow_rescues() -> list[int]:
    """The calling task's overflow-rescue counter (``[count]``, mutable)."""
    value = _OVERFLOW_RESCUES.get()
    if not isinstance(value, list):
        value = [0]
        _OVERFLOW_RESCUES.set(value)
    return value


def reset_turn_overflow_rescues() -> None:
    """Start a fresh overflow-rescue budget (call at every turn entry)."""
    _OVERFLOW_RESCUES.set([0])

# Compaction notices for the turn (they become the SSE ``compacted`` event). List
# inside a ContextVar, same format as the counters above: the
# loom runs in a child task (copied context) and the shared mutable list
# is how the notice reaches the turn's generator, which drains and emits it.
_TURN_NOTICES: ContextVar[object] = ContextVar("nexus_turn_notices", default=None)


def reset_turn_notices() -> None:
    """Start a fresh notice queue (call at the entry of each turn)."""
    _TURN_NOTICES.set([])


def push_compaction_notice(
    session_id: str | None,
    kind: str,
    messages_before: int,
    messages_after: int,
    *,
    archived: bool,
    tokens_after: int | None = None,
) -> None:
    """Enqueue a ``compacted`` event for the turn's generator to emit."""
    from datetime import UTC, datetime

    queue = _TURN_NOTICES.get()
    if not isinstance(queue, list):
        return  # outside a streaming turn (manual route, tests): no channel
    queue.append({
        "type": "compacted",
        "session_id": session_id or "",
        "kind": kind,
        "messages_before": messages_before,
        "messages_after": messages_after,
        "archived": bool(archived),
        "at": datetime.now(UTC).isoformat(),
        # Extra (not part of the public contract): post-compaction estimate,
        # so the `context` event reflects the new history before persisting.
        **({"tokens_after": int(tokens_after)} if tokens_after is not None else {}),
    })


def drain_turn_notices() -> list[dict]:
    queue = _TURN_NOTICES.get()
    if not isinstance(queue, list) or not queue:
        return []
    out = list(queue)
    queue.clear()
    return out


# Tracks the chain of card_ids whose lane-prompts have been auto-dispatched
# *into* the current execution context. Used by the lane-change hook to
# detect cycles (A→B→A) and cap cascade depth so a misconfigured set of
# lane prompts can't infinite-loop. ContextVars copy into asyncio.Tasks
# spawned via create_task, so the chain propagates through nested
# background dispatches without explicit plumbing.
DISPATCH_CHAIN: ContextVar[tuple[str, ...]] = ContextVar(
    "DISPATCH_CHAIN", default=()
)

# Snapshot of the session history passed to the current turn, as
# Nexus ChatMessage objects. Set by the agent loop before entering
# loom's turn, read by tools like context_status and fork_session
# that need to know the current context size. Empty list by default
# (tests, sub-agents).
CURRENT_HISTORY: ContextVar[list] = ContextVar(
    "CURRENT_HISTORY", default=[]
)

# The effective context window for the current turn. 0 = unknown.
CURRENT_CONTEXT_WINDOW: ContextVar[int] = ContextVar(
    "CURRENT_CONTEXT_WINDOW", default=0
)

# Set to True when the cumulative tool-result token budget is exceeded
# for the current turn. Read by the before_llm_call hook to inject a
# "synthesize now" hint into the system prompt.
TOOL_BUDGET_EXCEEDED: ContextVar[bool] = ContextVar(
    "TOOL_BUDGET_EXCEEDED", default=False
)

# Rendered one-line context-pressure directive for the current turn, or "" when
# there is room to spare. Set at each tool-result boundary from the live zone
# and read by the before_llm_call hook, which appends it to the system prompt —
# same delivery path as TOOL_BUDGET_EXCEEDED. Turn-scoped so concurrent turns
# on the shared Agent never read each other's pressure.
CONTEXT_PRESSURE: ContextVar[str] = ContextVar("CONTEXT_PRESSURE", default="")

# What changes between two model calls (clock, pressure, budget), written by the
# ``before_llm_call`` hook for the call that follows. The provider adapter appends it
# to a COPY of the outgoing messages: what the loop keeps as history never carries it.
TURN_NOTE: ContextVar[str] = ContextVar("TURN_NOTE", default="")

# True when this session has been pushed to the minimal prompt/tool tier by the
# overflow rescue ladder (see loop/overflow_rescue.py), independently of what
# the model's window would otherwise choose. Set at turn entry from the
# per-session ladder so the degradation persists across turns, and read by the
# prompt builder and the tool-discovery core — the two things that make up the
# fixed per-call cost.
DEGRADED_CONTEXT: ContextVar[bool] = ContextVar("DEGRADED_CONTEXT", default=False)

# Role-based tool allowlist for the current turn. None = all tools (admin /
# single-user). A frozenset of tool names = only these tools. Set by the
# chat_stream handler from the current user's role before each turn.
ALLOWED_TOOLS: ContextVar[frozenset[str] | None] = ContextVar(
    "ALLOWED_TOOLS", default=None
)

# Dashboard wizard sessions (``vault_dashboard.wizard_start``) only draw
# one widget/operation: without an allowlist the model wandered (skill_view, vault_read
# of unrelated areas) and fell into a ``notify_user`` loop. The marker is the prefix
# of ``session.context`` written when the session is created.
WIZARD_CONTEXT_PREFIX = "Dashboard wizard:"
WIZARD_TOOLS: frozenset[str] = frozenset(
    {"vault_list", "vault_read", "datatable_manage", "tool_search"}
)


# Satellite quick chat (cheap vision LLM, read-only). The marker is the
# ``session.context`` written when the session is created, so the allowlist
# belongs to the session and no later request can widen it.
QUICK_CONTEXT = "Satellite quick chat"
QUICK_TOOLS: frozenset[str] = frozenset(
    {"web_search", "web_scrape", "vault_search", "vault_read", "ocr_image"}
)


def allowed_tools_for_context(session_context: str | None) -> frozenset[str] | None:
    """Allowlist per session type; ``None`` = all tools."""
    if session_context == QUICK_CONTEXT:
        return QUICK_TOOLS
    if session_context and session_context.startswith(WIZARD_CONTEXT_PREFIX):
        return WIZARD_TOOLS
    return None


# Surface that launched the current turn — "web" | "chrome-extension" |
# "ios" | "coordinator" | "mcp" | "team". Set by the
# ChatTurnRunner from its ``origin`` (contextvars copy into the detached
# task, so tools dispatched inside the turn see it). Read by:
# - the `browser` tool gate (managed CDP Chrome is policy-blocked on
#   side-panel turns),
# - the prompt builder (per-surface standing instructions).
# Empty string = unknown/background context; gates treat it as unrestricted.
TURN_SURFACE: ContextVar[str] = ContextVar("nexus_turn_surface", default="")

# True while a ``bot_consult`` child turn runs as the *coordinator* guest
# (the chat owner consulted @<coordinator-name>). The child session has no
# project, so the prompt builder reads this to render the trimmed guest
# coordinator block instead of a bare unprojected identity.
CONSULT_GUEST: ContextVar[bool] = ContextVar("CONSULT_GUEST", default=False)
