# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A satellite hook goes into the queue: accepted once it is on disk, worker or no worker."""

from __future__ import annotations

import base64
import json
from collections.abc import Awaitable, Callable
from typing import Any

from .store import EventStore

_MAX_BYTES = 256 * 1024


def satellite_forwarder(events: EventStore, users: Any) -> Callable[[str, dict[str, Any]], Awaitable[int]]:
    async def forward(user_id: str, body: dict[str, Any]) -> int:
        user = users.get_user(user_id)
        if user is None or user.get("status") == "offboarded":
            return 403
        try:
            raw = base64.b64decode(body["payload_b64"], validate=True) if body["payload_b64"] else b""
        except ValueError:
            return 422
        if len(raw) > _MAX_BYTES:
            return 413
        try:
            payload: Any = json.loads(raw) if raw else {}
        except ValueError:
            payload = {"raw": raw.decode("utf-8", errors="replace")}
        source = str(body["source"])  # set by the relay from the authenticated device
        events.put("hook", user_id, "received", {"hook": body["hook"], "source": source, "body": payload},
                   f"{source}:{body['idempotency_key']}")
        return 202

    return forward
