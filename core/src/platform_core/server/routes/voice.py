# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``/voice/ws``: real-time voice over a WebSocket (satellite / native clients).

Protocol (one conversation per socket):

* client -> server, first frame, text JSON: ``{"type":"start","sample_rate":24000,
  "session_id":"<optional>"}``. ``sample_rate`` is used in BOTH directions.
* server -> client: ``{"type":"ready","sample_rate":N,"session_id":"..."}``.
* client -> server, binary: mono PCM16 little-endian microphone audio (~20 ms frames).
  Text JSON ``{"type":"interrupt"}`` stops the agent talking; ``{"type":"stop"}`` ends.
* server -> client, binary: mono PCM16 agent audio at the same rate.
  Text JSON events: ``transcript`` (``role``, ``text``, ``final``), ``interrupt``
  (drop buffered playback), ``error``, ``end``.

Security: Starlette's ``BaseHTTPMiddleware`` (our auth gate) does not see WebSocket
scopes, so this route re-applies the same policy: proxied -> refuse, loopback ->
allow, otherwise a static/pairing bearer token. Gated by ``can_voice``.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
from typing import Any, AsyncIterator

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect

from ... import host_policy
from ...i18n import ACCOUNT_LANG_HEADER, remember_account_language
from ...voice import VoiceConfig, VoiceEvent, VoiceNotAllowed, VoiceSession
from ...voice.cascaded import CascadedBackend
from ...voice.adapters import VOICE_CONTEXT, VoiceLang, make_fast_llm, make_llm, make_stt, make_tts

log = logging.getLogger(__name__)
router = APIRouter()

_PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "cf-ray", "cf-connecting-ip", "ngrok-trace-id")
_ALLOWED_RATES = (16000, 22050, 24000, 44100, 48000)
_START_TIMEOUT_S = 10.0
_MAX_FRAME_BYTES = 64 * 1024
_MAX_TEXT_CHARS = 2000


def ws_authorized(ws: WebSocket) -> bool:
    """Mirror of ``LoopbackOrTokenMiddleware`` for WebSocket handshakes."""
    h = ws.headers
    if any(h.get(name) for name in _PROXY_HEADERS):
        return False
    host = ws.client.host if ws.client else "127.0.0.1"
    if host in ("127.0.0.1", "::1", "localhost", ""):
        return True
    tokens: list[str] = []
    env_token = os.environ.get("NEXUS_ACCESS_TOKEN", "")
    if env_token:
        tokens.append(env_token)
    try:
        from ...pairing import ClientTokenStore

        paired = ClientTokenStore().current()
        if paired:
            tokens.append(paired)
    except Exception:  # noqa: BLE001 — fail closed below
        log.debug("voice ws: pairing store unavailable", exc_info=True)
    provided = ""
    auth = h.get("authorization", "")
    if auth.lower().startswith("bearer "):
        provided = auth[7:].strip()
    provided = provided or ws.query_params.get("token", "")
    return bool(provided) and any(
        hmac.compare_digest(provided.encode(), t.encode()) for t in tokens
    )


def _lang() -> str:
    from ...i18n import account_language

    return "pt" if (account_language() or "").lower().startswith("pt") else "en"


async def _mic_frames(ws: WebSocket, backend: CascadedBackend) -> AsyncIterator[bytes]:
    """Binary frames -> mic audio; control frames handled inline; ends on stop/disconnect."""
    while True:
        try:
            msg = await ws.receive()
        except WebSocketDisconnect:
            return
        if msg["type"] == "websocket.disconnect":
            return
        data = msg.get("bytes")
        if data is not None:
            if len(data) <= _MAX_FRAME_BYTES:
                yield data
            continue
        text = msg.get("text")
        if text:
            try:
                ctl = json.loads(text)
            except ValueError:
                continue
            kind = ctl.get("type") if isinstance(ctl, dict) else None
            if kind == "interrupt":
                await backend.interrupt()
            elif kind == "text":
                typed = ctl.get("text")
                submit = getattr(backend, "submit_text", None)
                if isinstance(typed, str) and submit is not None:
                    await submit(typed[:_MAX_TEXT_CHARS])
            elif kind == "stop":
                return


async def _send_event(ws: WebSocket, ev: VoiceEvent) -> None:
    if ev.kind == "audio_out":
        await ws.send_bytes(ev.audio)
        return
    await ws.send_json(
        {"type": ev.kind, "text": ev.text, "role": ev.role, "final": ev.final}
    )


@router.websocket("/voice/ws")
async def voice_ws(ws: WebSocket) -> None:
    if not ws_authorized(ws):
        await ws.close(code=4401)
        return
    if not host_policy.feature_allowed("can_voice"):
        await ws.close(code=4403)
        return
    # BaseHTTPMiddleware-style language middleware does not see WebSocket scopes either
    remember_account_language(ws.headers.get(ACCOUNT_LANG_HEADER))
    await ws.accept()
    try:
        start: Any = await asyncio.wait_for(ws.receive_json(), _START_TIMEOUT_S)
    except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
        await ws.close(code=4400)
        return
    if not isinstance(start, dict) or start.get("type") != "start":
        await ws.close(code=4400)
        return
    rate = start.get("sample_rate", 24000)
    if rate not in _ALLOWED_RATES:
        await ws.send_json({"type": "error", "text": f"unsupported sample_rate {rate}"})
        await ws.close(code=4400)
        return

    app = ws.app
    store, agent, tracker = app.state.sessions, app.state.agent, app.state.job_tracker
    requested = start.get("session_id")
    session = store.get_or_create(
        requested if isinstance(requested, str) and requested else None,
        context=VOICE_CONTEXT,
    )
    call_lang = VoiceLang(_lang())
    backend = CascadedBackend(
        make_stt(call_lang),
        make_fast_llm(
            agent=agent,
            full_llm=make_llm(agent=agent, store=store, tracker=tracker, session=session),
            lang=call_lang,
        ),
        make_tts(rate, lang=call_lang),
    )

    async def no_tools(name: str, args: dict) -> tuple[str, bool]:
        return "Tools run inside the agent turn on this backend.", True

    async def emit(ev: VoiceEvent) -> None:
        await _send_event(ws, ev)

    vs = VoiceSession(backend, VoiceConfig(backend="cascaded", sample_rate=rate), no_tools, emit)
    await ws.send_json({"type": "ready", "sample_rate": rate, "session_id": session.id})
    try:
        await vs.run(_mic_frames(ws, backend))
    except VoiceNotAllowed:
        await ws.close(code=4403)
        return
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        log.exception("[voice] ws session failed")
    try:
        await ws.send_json({"type": "end", "text": "", "role": "", "final": True})
        await ws.close()
    except Exception:  # noqa: BLE001 — peer already gone
        pass
