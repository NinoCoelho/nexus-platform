# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Bind the cascaded backend to the real Nexus pieces.

- STT  -> ``multimodal.transcribe_bytes`` (local faster-whisper or remote, per config)
- TTS  -> ``tts.synthesize`` (Piper), resampled to the session rate
- LLM  -> the normal chat turn (``launch_turn``): same model routing, tools, vault,
          permissions, history and cost tracking as the text chat. Deltas are read
          from the session bus.
"""

from __future__ import annotations

import logging
from typing import Any, AsyncIterator

from .audio import pcm_to_wav, resample_pcm16
from .cascaded import Llm, Stt, Tts, wav_to_pcm

log = logging.getLogger(__name__)

# Surface/origin tag: selects the spoken-reply prompt block (agent/prompt_builder.py).
VOICE_SURFACE = "satellite-voice"
# sessions.context stamp for sessions this surface creates.
VOICE_CONTEXT = "Satellite voice"

NEEDS_SCREEN = "Preciso da sua confirmação na tela. "


def make_stt() -> Stt:
    async def stt(pcm: bytes, rate: int) -> str:
        from ..i18n import account_language
        from ..multimodal import transcribe_bytes

        # The account language is the best prior for short utterances (config still wins). The worker
        # keeps the core code ("pt-BR"); Whisper wants the ISO 639-1 primary subtag ("pt").
        lang = (account_language() or "").split("-")[0].lower() or None
        return await transcribe_bytes(pcm_to_wav(pcm, rate), "audio/wav", language=lang, realtime=True)

    return stt


def make_tts(rate: int) -> Tts:
    async def tts(sentence: str) -> bytes:
        from ..tts import TTSError, synthesize

        result = await synthesize(sentence)
        if not result.audio:
            raise TTSError("TTS engine returned no audio (client-side rendering)")
        pcm, src = wav_to_pcm(result.audio)
        return resample_pcm16(pcm, src, rate)

    return tts


def make_llm(
    *, agent: Any, store: Any, tracker: Any, session: Any, model_id: str = ""
) -> Llm:
    """One spoken turn = one chat turn on ``session``; yields assistant text deltas."""

    async def llm(text: str) -> AsyncIterator[str]:
        from ..server.services.chat_turn_runner import cancel_running_turn
        from ..server.services.turn_launcher import launch_turn

        # is_voice stays False on purpose: the runner's spoken ack would speak over
        # this pipeline, which already streams the real reply.
        outcome = await launch_turn(
            agent=agent,
            store=store,
            tracker=tracker,
            session=session,
            message=text,
            model_id=model_id,
            origin=VOICE_SURFACE,
        )
        if outcome.error:
            raise RuntimeError(outcome.error)
        finished = False
        try:
            # launch_turn reset the replay buffer for this turn, so subscribing after
            # it loses nothing.
            async for ev in store.subscribe_with_replay(session.id, client="voice"):
                if ev.kind == "delta":
                    chunk = ev.data.get("text") or ""
                    if chunk:
                        yield chunk
                elif ev.kind == "user_request":
                    # HITL cannot be answered by voice; say so, keep waiting.
                    yield NEEDS_SCREEN
                elif ev.kind == "error":
                    raise RuntimeError(str(ev.data.get("message") or ev.data.get("error") or "error"))
                elif ev.kind == "turn_settled":
                    finished = True
                    return
        finally:
            if not finished:
                # barge-in / disconnect: stop the model instead of letting it run on
                cancel_running_turn(session.id)

    return llm
