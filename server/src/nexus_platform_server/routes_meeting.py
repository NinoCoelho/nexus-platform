# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/api/meeting/ws — relay of a meeting-mode socket (mic + system audio) to the user's worker.

Same transport, auth and ``can_voice`` gate as ``/api/voice/ws`` (see ``routes_voice.relay``); the meeting runs in the
worker (``/meeting/ws``) and files its transcript in the user's vault. Meetings are long, so the session cap is hours,
and one meeting per user at a time.
"""

from __future__ import annotations

from fastapi import APIRouter, WebSocket

from .routes_voice import relay

router = APIRouter()

MAX_SESSION_SECS = 6 * 3600
MAX_CONCURRENT_PER_USER = 1
_WORKER_URI = "ws://worker/meeting/ws"


@router.websocket("/api/meeting/ws")
async def meeting_ws(ws: WebSocket) -> None:
    await relay(ws, uri=_WORKER_URI, slot_attr="meeting_slots", max_concurrent=MAX_CONCURRENT_PER_USER, max_secs=MAX_SESSION_SECS)
