# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Frames that keep the user's satellites in step with the inbox.

The inbox is the source of truth; these frames only tell a connected computer what to put on
(or take off) the screen. A satellite that is offline gets the unread list on reconnect.
"""

from __future__ import annotations

import logging
import time
from typing import Any

log = logging.getLogger(__name__)

SYNC_LIMIT = 50


def item_view(row: dict[str, Any]) -> dict[str, Any]:
    ref = {k: v for k, v in (row.get("ref") or {}).items() if k != "dedupe_key"}
    return {"id": row["id"], "kind": row["kind"], "title": row["title"], "body": str(row.get("body") or "")[:500],
            "ref": ref, "created_at": row.get("created_at")}


def expired(row: dict[str, Any]) -> bool:
    """An approval that already timed out can no longer be answered."""
    until = (row.get("ref") or {}).get("expires_at")
    return isinstance(until, (int, float)) and until < time.time()


def sync_payload(store: Any, user_id: str) -> dict[str, Any] | None:
    """Unread notices for a satellite that just connected; None when there is nothing."""
    try:
        rows = store.inbox_list(user_id, unread_only=True, limit=SYNC_LIMIT)
    except Exception:  # noqa: BLE001 — the notice list never breaks the relay handshake
        log.warning("notice sync skipped", exc_info=True)
        return None
    gone = [r["id"] for r in rows if expired(r)]
    if gone:
        store.inbox_mark_read(user_id, gone)
    items = [item_view(r) for r in rows if r["id"] not in gone]
    if not items:
        return None
    return {"items": items, "unread": store.inbox_unread_count(user_id)}


async def to_satellites(platform: Any, user_id: str, type_: str, **fields: Any) -> None:
    """Best effort to every connected computer of the user."""
    hub = getattr(platform, "relay_hub", None)
    if hub is None:
        return
    for device_id in hub.user_devices_connected(user_id):
        try:
            await hub.send_to_device(device_id, type_, **fields)
        except Exception:  # noqa: BLE001 — a dead socket never fails the action
            log.warning("notice frame %s not sent (device %s)", type_, device_id, exc_info=True)


async def announce(platform: Any, user_id: str, nid: int) -> None:
    row = platform.store.inbox_get(user_id, nid)
    if row is not None:
        await to_satellites(platform, user_id, "notice", item=item_view(row),
                            unread=platform.store.inbox_unread_count(user_id))


async def announce_gone(platform: Any, user_id: str, ids: list[int], type_: str = "notice_read") -> None:
    if ids:
        await to_satellites(platform, user_id, type_, ids=ids,
                            unread=platform.store.inbox_unread_count(user_id))
