# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""One call to notify another user: an inbox row (always) + a best-effort push.

The inbox is the source of truth (the web polls it). Push is a nudge only: payloads carry
``{kind, ref}`` and never the content, and a missing/disabled sender or any APNs error
never fails the action that raised the notification.
"""

from __future__ import annotations

import logging
from typing import Any

from .notices import announce

log = logging.getLogger(__name__)


async def notify(
    platform: Any, user_id: str, *, kind: str, title: str, body: str = "",
    ref: dict[str, Any] | None = None, actor_id: str = "",
) -> int:
    nid = platform.store.inbox_add(user_id, kind, title, body, ref, actor_id)
    await announce(platform, user_id, nid)
    sender = getattr(platform, "push_sender", None)
    if sender is None or not getattr(sender, "enabled", False):
        return nid
    try:
        from .routes_devices import list_user_tokens

        rows = list_user_tokens(platform.store, user_id)
        if rows:
            await sender.send(rows, title=title, body="",
                              data={"kind": kind, "inbox_id": nid, **(ref or {})})
    except Exception:  # noqa: BLE001 — push is best-effort; the inbox row is already stored
        log.warning("notify: push failed (user %s, kind %s)", user_id, kind, exc_info=True)
    return nid
