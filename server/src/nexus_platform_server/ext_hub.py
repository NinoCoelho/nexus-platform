# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Chrome extension command queue (remote page tool), scoped per user.

The worker does NOT execute the ``page`` tool (invariant no. 1): with ``page`` in
``bridge_tools`` it comes back as a proxy stub and the gateway dispatches it here. The
user's extension (side panel) pulls commands by long-poll
(``GET /ext/commands``) and returns the result (``POST /ext/results``).

Guarantees: a command is only delivered to its owner; a result is only accepted
from the command's owner; presence = recent last poll; nothing stays stuck — the
dispatch expires by timeout and the command leaves the queue.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

PRESENCE_TTL = 45.0  # s without a poll = extension absent
MAX_QUEUE = 16  # pending commands per user
MAX_PAGE_TIMEOUT_MS = 300_000

# Actions that change the page — the extension requires user confirmation in the
# panel (the policy applies ON THE CLIENT; the server only labels).
MUTABLE_ACTIONS = frozenset({"click", "type", "navigate", "js"})
READ_ACTIONS = frozenset(
    {
        "read", "transcript", "find_element", "inspect_element", "viewport_info",
        "page_signature", "interactive_map", "screenshot", "scroll",
    }
)
# Depend on local-core state (saved flows, auxiliary model): outside the
# scope of the remote extension.
UNSUPPORTED_ACTIONS = frozenset({"save_flow", "replay", "flows", "extract"})


class ExtOffline(Exception):
    pass


class ExtBusy(Exception):
    pass


class ExtTimeout(Exception):
    pass


class ExtensionHub:
    def __init__(self) -> None:
        self._queues: dict[str, list[dict[str, Any]]] = {}
        self._events: dict[str, asyncio.Event] = {}
        self._seen: dict[str, dict[str, float]] = {}
        self._pending: dict[str, tuple[str, asyncio.Future]] = {}

    # --- presence ----------------------------------------------------------
    def touch(self, user_id: str, client_id: str) -> None:
        self._seen.setdefault(user_id, {})[client_id or "default"] = time.monotonic()

    def connected(self, user_id: str) -> bool:
        now = time.monotonic()
        seen = self._seen.get(user_id) or {}
        for cid in [c for c, t in seen.items() if now - t > PRESENCE_TTL]:
            seen.pop(cid, None)
        return bool(seen)

    # --- worker -> extension -----------------------------------------------
    async def dispatch(self, user_id: str, args: dict[str, Any], timeout_ms: int) -> dict[str, Any]:
        if not self.connected(user_id):
            raise ExtOffline()
        queue = self._queues.setdefault(user_id, [])
        if len(queue) >= MAX_QUEUE:
            raise ExtBusy()
        cmd_id = uuid.uuid4().hex
        action = str(args.get("action") or "")
        cmd = {
            "id": cmd_id,
            "args": args,
            "mutable": action in MUTABLE_ACTIONS or action not in READ_ACTIONS,
            "timeout_ms": min(max(timeout_ms, 1000), MAX_PAGE_TIMEOUT_MS),
        }
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[cmd_id] = (user_id, fut)
        queue.append(cmd)
        self._event(user_id).set()
        try:
            return await asyncio.wait_for(fut, timeout=cmd["timeout_ms"] / 1000.0)
        except asyncio.TimeoutError:
            raise ExtTimeout() from None
        finally:
            self._pending.pop(cmd_id, None)
            q = self._queues.get(user_id)
            if q and cmd in q:
                q.remove(cmd)

    # --- extension -> gateway ---------------------------------------------
    async def poll(self, user_id: str, client_id: str, wait_s: float) -> list[dict[str, Any]]:
        self.touch(user_id, client_id)
        deadline = time.monotonic() + max(0.0, wait_s)
        while True:
            queue = self._queues.get(user_id)
            if queue:
                batch, self._queues[user_id] = list(queue), []
                return batch
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return []
            event = self._event(user_id)
            event.clear()
            try:
                await asyncio.wait_for(event.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                self.touch(user_id, client_id)
                return []

    def submit(self, user_id: str, cmd_id: str, payload: dict[str, Any]) -> bool:
        entry = self._pending.get(cmd_id)
        if entry is None or entry[0] != user_id or entry[1].done():
            return False
        entry[1].set_result(payload)
        return True

    def _event(self, user_id: str) -> asyncio.Event:
        return self._events.setdefault(user_id, asyncio.Event())
