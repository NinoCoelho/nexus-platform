# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tells the gateway how this user's turns progress, for the phone's pushes.

Only ids, the tool name and the outcome leave the worker: never message text,
tool arguments or results. Best-effort: a full queue or a failed POST is dropped.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

log = logging.getLogger(__name__)

# APNs budgets Live Activity updates; one tool change every few seconds is plenty.
_TOOL_INTERVAL_S = 3.0


class TurnEvents:
    """Turns bus events into the gateway's ``/internal/push/events`` bodies."""

    def __init__(
        self,
        post: Callable[[dict[str, Any]], None],
        bot_of: Callable[[str], str],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._post = post
        self._bot_of = bot_of
        self._clock = clock
        self._outcome: dict[str, str] = {}
        self._last_tool: dict[str, float] = {}
        self._waiting: set[str] = set()

    def handle(self, session_id: str, kind: str, data: dict[str, Any]) -> None:
        event: dict[str, Any] = {"session_id": session_id}
        if kind == "turn_started":
            self._outcome.pop(session_id, None)
            event["kind"] = "started"
        elif kind == "tool_exec_start":
            now = self._clock()
            if now - self._last_tool.get(session_id, float("-inf")) < _TOOL_INTERVAL_S:
                return
            self._last_tool[session_id] = now
            event |= {"kind": "tool", "tool": str(data.get("name") or "")[:80]}
        elif kind == "user_request":
            self._waiting.add(session_id)
            event["kind"] = "needs_input"
        elif kind in ("user_request_answered", "user_request_cancelled"):
            if session_id not in self._waiting:
                return
            self._waiting.discard(session_id)
            event["kind"] = "resumed"
        elif kind == "error":
            cancelled = data.get("reason") in ("cancelled", "interrupted")
            self._outcome[session_id] = "cancelled" if cancelled else "error"
            return
        elif kind == "turn_settled":
            self._waiting.discard(session_id)
            self._last_tool.pop(session_id, None)
            event |= {"kind": "finished", "outcome": self._outcome.pop(session_id, "ok")}
        else:
            return
        event["bot_id"] = self._bot_of(session_id)
        self._post(event)


def register(app: Any, *, gateway_url: str, instance_token: str) -> None:
    """Follow the app's session bus; the work happens on a daemon thread."""
    sessions = app.state.sessions
    events: queue.Queue[tuple[str, str, dict[str, Any]]] = queue.Queue(maxsize=200)
    bots: dict[str, str] = {}
    client = httpx.Client(
        base_url=gateway_url, timeout=10.0,
        headers={"Authorization": f"Bearer {instance_token}"},
    )

    def bot_of(session_id: str) -> str:
        if session_id not in bots:
            try:
                session = sessions.get(session_id)
                bots[session_id] = str(getattr(session, "project_id", None) or "")
            except Exception:  # noqa: BLE001 — the deep link then opens the coordinator
                return ""
        return bots[session_id]

    def post(body: dict[str, Any]) -> None:
        try:
            client.post("/internal/push/events", json=body)
        except httpx.HTTPError as exc:
            log.debug("push event not delivered (%s)", type(exc).__name__)

    follower = TurnEvents(post, bot_of)

    def drain() -> None:
        while True:
            session_id, kind, data = events.get()
            try:
                follower.handle(session_id, kind, data)
            except Exception:  # noqa: BLE001 — never lose the thread
                log.exception("push events: failed to handle %s", kind)

    def hook(session_id: str, kind: str, data: dict[str, Any]) -> None:
        try:
            events.put_nowait((session_id, kind, data))
        except queue.Full:
            log.debug("push events: queue full, dropping %s", kind)

    sessions.turn_hook = hook
    threading.Thread(target=drain, name="push-events", daemon=True).start()
