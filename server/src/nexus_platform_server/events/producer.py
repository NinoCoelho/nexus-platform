# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""What a poller calls to hand over an event: queue it and nothing else."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from .store import EventStore

_MAX_PAYLOAD = 16 * 1024


def producer(store: EventStore, source: str) -> Callable[[str, dict[str, Any]], Awaitable[int]]:
    """``deliver`` of a poller: its cursor only advances on 202, so after the row is on disk."""

    async def deliver(user_id: str, body: dict[str, Any]) -> int:
        if len(json.dumps(body["payload"])) > _MAX_PAYLOAD:
            return 413
        store.put(source, user_id, str(body["event"]), body["payload"], str(body["idempotency_key"]))
        return 202

    return deliver
