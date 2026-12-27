# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``deliver_message`` — a background run leaves a message in its bot's chat.

``notify_user`` is an ambient toast for a turn somebody is watching. This one is for work
nobody is watching: the text stays in the bot's chat, unread until the user opens it.
"""

from __future__ import annotations

import json
from typing import Any

from .context import CURRENT_SESSION_ID, UNATTENDED
from .llm import ToolSpec

DELIVER_MESSAGE_TOOL = ToolSpec(
    name="deliver_message",
    description=(
        "Leave a message for the user in your own chat and notify them on screen. Only for "
        "background runs (a card, a workflow, a scheduled event), where nobody reads your "
        "reply. Use it when the user asked for a result or report, when something needs their "
        "attention or decision, or when you found something they would want to know. Do NOT use "
        "it for a routine run with nothing new. Put everything in one call: the user sees title "
        "and summary in the notification, and the whole body in the chat. In a normal "
        "conversation just reply instead."
    ),
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "What this is about, in the user's language (max 120 chars)."},
            "summary": {"type": "string", "description": "One or two plain sentences with the outcome (max 500 chars)."},
            "body": {"type": "string", "description": "Optional full report in Markdown. Link vault files instead of pasting them."},
        },
        "required": ["title", "summary"],
    },
)


class DeliverMessageHandler:
    def __init__(self, *, session_store: Any) -> None:
        self._sessions = session_store

    async def invoke(self, args: dict[str, Any]) -> str:
        from ..server.services.background_turn import started_at
        from ..server.services.bot_messages import get_service

        title, summary = (str(args.get(k) or "").strip() for k in ("title", "summary"))
        if not title or not summary:
            return json.dumps({"ok": False, "error": "title and summary are required"})
        if not UNATTENDED.get():
            return json.dumps({"ok": False, "error": "the user is in this conversation: put it in your reply"})
        svc, sid = get_service(), CURRENT_SESSION_ID.get(None)
        if svc is None or not sid:
            return json.dumps({"ok": False, "error": "message delivery is not available here"})
        session = self._sessions.get(sid)
        return json.dumps(svc.deliver(
            title=title, summary=summary, body=str(args.get("body") or ""), run_session=sid,
            project_id=getattr(session, "project_id", None), since=started_at(sid),
        ))


__all__ = ["DELIVER_MESSAGE_TOOL", "DeliverMessageHandler"]
