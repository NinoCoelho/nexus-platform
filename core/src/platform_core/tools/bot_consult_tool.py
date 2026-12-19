# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""bot_consult — the chat owner talks to another bot as a sub-agent.

When the user @mentions bots in an ordinary (non-team) chat, the owner keeps
the turn and coordinates: it consults each mentioned bot with this tool and
then answers the user itself. Each consulted bot runs a full agent loop (its
persona, vault and tools, minus HITL) in a hidden child session; repeated
consults of the same bot within one turn continue that child's history, so
the conversation behaves like a temporary group chat.

State is per parent session and lives until the owner's turn settles
(:func:`end_consults`, called by ``ChatTurnRunner``) — with a TTL as a
backstop for surfaces that never call it.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any

from ..agent.llm import ToolSpec

MAX_CONSULTS_PER_TURN = 12
_STATE_TTL_S = 900.0  # idle backstop for surfaces without end_consults
_MAX_INLINE_REPLY = 12_000

BOT_CONSULT_TOOL = ToolSpec(
    name="bot_consult",
    description=(
        "Consult another bot (by its @handle) as a sub-agent and get its reply. "
        "Use it when the user @mentions other bots: you stay in charge of the "
        "turn, ask each bot what you need (it only sees what you send), may "
        "run several rounds with the same bot (it remembers earlier rounds in "
        "this turn) or ask one bot to react to another's answer, then answer "
        "the user yourself."
    ),
    parameters={
        "type": "object",
        "properties": {
            "bot": {
                "type": "string",
                "description": "The bot's @handle (with or without the @).",
            },
            "message": {
                "type": "string",
                "description": "What you say to the bot — include the context it needs.",
            },
        },
        "required": ["bot", "message"],
    },
)

_lock = threading.Lock()
# parent_sid -> {"children": {bot_key: {"sid": str, "history": list|None}},
#                "count": int, "ts": float}
_STATE: dict[str, dict[str, Any]] = {}


def end_consults(parent_session_id: str) -> None:
    """Forget the temporary group for ``parent_session_id`` (turn settled)."""
    with _lock:
        _STATE.pop(parent_session_id, None)


def _state_for(parent_session_id: str) -> dict[str, Any]:
    now = time.monotonic()
    with _lock:
        for sid in [s for s, v in _STATE.items() if now - v["ts"] > _STATE_TTL_S]:
            _STATE.pop(sid, None)
        st = _STATE.setdefault(parent_session_id, {"children": {}, "count": 0, "ts": now})
        st["ts"] = now
        return st


def _err(msg: str, **extra: Any) -> str:
    return json.dumps({"ok": False, "error": msg, **extra}, ensure_ascii=False)


def _own_project_id(session_id: str, project_store: Any) -> str | None:
    try:
        proj = project_store.get_project_for_session(session_id)
        return proj.id if proj else None
    except Exception:
        return None


def resolve_consult_target(
    ref: str,
    *,
    own_project_id: str | None,
    project_store: Any,
    coordinator: dict | None | bool = None,
) -> tuple[str, Any] | None:
    """``("bot", Project)`` / ``("coordinator", identity)`` for ``ref``."""
    from ..agent.bots import resolve_mention_target

    handle = (ref or "").strip().lstrip("@").strip().lower()
    if not handle:
        return None
    return resolve_mention_target(
        f"@{handle}",
        own_project_id=own_project_id,
        project_store=project_store,
        coordinator=coordinator,
    )


async def handle_bot_consult(
    args: dict[str, Any],
    *,
    runner: Any,
    project_store: Any = None,
    coordinator: dict | None | bool = None,
    is_coordinator_session: Any = None,
) -> str:
    from ..agent.context import CURRENT_SESSION_ID, SUBAGENT_DEPTH

    if runner is None:
        return _err("bot_consult is not available in this context")
    if SUBAGENT_DEPTH.get() > 0:
        return _err("a consulted bot cannot consult other bots; answer with what you have")
    parent_sid = CURRENT_SESSION_ID.get()
    if not parent_sid:
        return _err("no active session")
    ref = str(args.get("bot") or "")
    message = str(args.get("message") or "").strip()
    if not message:
        return _err("message is required")

    if project_store is None:
        from ..home import sessions_db
        from ..server.project_store import ProjectStore

        project_store = ProjectStore(sessions_db())
    own_pid = _own_project_id(parent_sid, project_store)
    handle = ref.strip().lstrip("@").lower()
    try:
        own_handle = project_store.get(own_pid).handle if own_pid else None
    except Exception:
        own_handle = None
    if own_handle and handle == own_handle:
        return _err("that is you — consult a different bot")

    target = resolve_consult_target(
        ref, own_project_id=own_pid, project_store=project_store, coordinator=coordinator
    )
    if target is None:
        return _err(f"unknown bot @{handle}")
    kind, val = target
    if kind == "coordinator":
        try:
            if is_coordinator_session is not None and is_coordinator_session(parent_sid):
                return _err("that is you — consult a different bot")
        except Exception:
            pass
        bot = {"id": str(val.get("id") or "main"), "handle": val.get("handle"), "name": val.get("name")}
        project_id = None
        guest = True
    else:
        bot = {"id": val.id, "handle": val.handle, "name": val.name}
        project_id = val.id
        guest = False

    st = _state_for(parent_sid)
    with _lock:
        if st["count"] >= MAX_CONSULTS_PER_TURN:
            return _err(
                f"consult limit reached ({MAX_CONSULTS_PER_TURN} per turn); "
                "answer the user with what you have"
            )
        st["count"] += 1
        child = st["children"].get(bot["id"])

    result = await runner(
        parent_session_id=parent_sid,
        bot=bot,
        project_id=project_id,
        guest_coordinator=guest,
        message=message,
        consult_id=uuid.uuid4().hex[:12],
        child_session_id=child["sid"] if child else None,
        history=child["history"] if child else None,
    )
    child_sid = result.get("child_session_id")
    with _lock:
        if child_sid:
            st["children"][bot["id"]] = {"sid": child_sid, "history": result.get("messages")}

    reply = str(result.get("reply") or "")
    out: dict[str, Any] = {
        "ok": result.get("error") is None,
        "bot": {"handle": bot["handle"], "name": bot["name"]},
        "reply": reply[:_MAX_INLINE_REPLY] + ("\n…[truncated]" if len(reply) > _MAX_INLINE_REPLY else ""),
        "child_session_id": child_sid,
    }
    if result.get("error"):
        out["error"] = result["error"]
    return json.dumps(out, ensure_ascii=False)
