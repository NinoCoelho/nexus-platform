# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/api/voice/ws — WebSocket relay from a client (satellite) to the user's worker.

The gateway authenticates the user, enforces ``can_voice`` and per-user limits, wakes
the worker and relays frames to the worker's ``/voice/ws`` over its unix socket. The
voice pipeline itself (STT -> agent -> TTS) runs in the worker; nothing of it lives here.

Auth: ``Authorization: Bearer`` or ``?token=`` (browser/WebView sockets cannot set
headers). Refusals are sent as a close code right after accept (4401 auth / 4403 feature off / 4429 limit) so the
client can tell them apart. No client header is forwarded: the worker refuses proxy headers.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .capabilities import flag_allowed
from .proxy import _LANG_HEADER, _account_language

log = logging.getLogger(__name__)
router = APIRouter()

MAX_SESSION_SECS = 3600
MAX_CONCURRENT_PER_USER = 2
MAX_FRAME_BYTES = 64 * 1024
_WORKER_URI = "ws://worker/voice/ws"


def _auth_shim(ws: WebSocket) -> Any:
    """``principal_from_bearer`` only reads ``.headers``; fold ``?token=`` into them."""
    headers = {k.lower(): v for k, v in ws.headers.items()}
    if not headers.get("authorization"):
        token = ws.query_params.get("token", "")
        if token:
            headers["authorization"] = f"Bearer {token}"
    return SimpleNamespace(headers=headers)


async def _connect_worker(uds_path: str, lang: str | None = None, uri: str = _WORKER_URI):
    """Open the worker-side socket. Separate function so tests can substitute it.

    The only header sent is the account language (it comes from the authenticated account,
    never from the client): it steers speech recognition in the worker."""
    from websockets.asyncio.client import unix_connect

    headers = {_LANG_HEADER: lang} if lang else None
    return await unix_connect(
        uds_path, uri, max_size=MAX_FRAME_BYTES * 4, open_timeout=10,
        additional_headers=headers,
    )


def _slots(app: Any, attr: str = "voice_slots") -> dict[str, int]:
    slots = getattr(app.state, attr, None)
    if slots is None:
        slots = {}
        setattr(app.state, attr, slots)
    return slots


async def _client_to_worker(ws: WebSocket, upstream: Any, touch) -> None:
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return
        touch()
        data = msg.get("bytes")
        if data is not None:
            if len(data) <= MAX_FRAME_BYTES:
                await upstream.send(data)
            continue
        text = msg.get("text")
        if text is not None and len(text) <= MAX_FRAME_BYTES:
            await upstream.send(text)


async def _worker_to_client(ws: WebSocket, upstream: Any, touch) -> None:
    async for frame in upstream:
        touch()
        if isinstance(frame, bytes):
            await ws.send_bytes(frame)
        else:
            await ws.send_text(frame)


@router.websocket("/api/voice/ws")
async def voice_ws(ws: WebSocket) -> None:
    await relay(ws, uri=_WORKER_URI, slot_attr="voice_slots", max_concurrent=MAX_CONCURRENT_PER_USER, max_secs=MAX_SESSION_SECS)


async def relay(ws: WebSocket, *, uri: str, slot_attr: str, max_concurrent: int, max_secs: float) -> None:
    """Authenticates, applies ``can_voice`` and the per-user cap, wakes the worker and relays frames to ``uri``.

    Shared by the voice call and meeting mode: same transport, same gate, different worker route and limits."""
    platform = ws.app.state.platform
    # Accept first, then close with a code on refusal: a close BEFORE accept reaches the client as a bare HTTP 403 that
    # cannot tell "not signed in" from "feature off" from "already running", and the app would blame the login.
    await ws.accept()
    try:
        principal = platform.auth.principal_from_bearer(_auth_shim(ws))
    except Exception:  # noqa: BLE001 — ApiProblem (e.g. a feature off) or a store error
        principal = None
    if principal is None:
        await ws.close(code=4401)
        return
    user = platform.store.get_user(principal.user_id)
    plan = platform.store.get_plan(str((user or {}).get("plan_id") or ""))
    if not flag_allowed(plan, "can_voice"):
        await ws.close(code=4403)
        return

    slots = _slots(ws.app, slot_attr)
    if slots.get(principal.user_id, 0) >= max_concurrent:
        await ws.close(code=4429)
        return
    slots[principal.user_id] = slots.get(principal.user_id, 0) + 1
    counted = None  # the handle whose active_streams we incremented
    try:
        supervisor = platform.supervisor
        try:
            handle = await supervisor.ensure(principal.user_id)
            upstream = await _connect_worker(
                handle.uds_path, _account_language(platform, principal.user_id), uri
            )
        except Exception as exc:  # noqa: BLE001
            log.info("voice: worker unavailable for %s: %s", principal.user_id, exc)
            await ws.send_json({"type": "error", "text": "worker unavailable"})
            await ws.close(code=1013)
            return
        handle.active_streams += 1  # keeps the idle sweeper off a live call
        counted = handle

        def touch() -> None:
            supervisor.touch(handle)

        tasks = [
            asyncio.create_task(_client_to_worker(ws, upstream, touch)),
            asyncio.create_task(_worker_to_client(ws, upstream, touch)),
        ]
        try:
            await asyncio.wait(tasks, timeout=max_secs, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                # Runs even if this handler is cancelled mid-cleanup (server shutdown):
                # the worker-side socket must never be left open.
                code = getattr(upstream, "close_code", None)
                with contextlib.suppress(Exception):
                    await upstream.close()
                # A worker-side refusal (4403 feature off, 4400 bad start) is the client's answer.
                forward = code if code in (4400, 4403) else 1000
                with contextlib.suppress(Exception, WebSocketDisconnect):
                    await ws.close(code=forward)
    finally:
        if counted is not None:
            counted.active_streams -= 1
        slots[principal.user_id] = max(0, slots.get(principal.user_id, 1) - 1)
