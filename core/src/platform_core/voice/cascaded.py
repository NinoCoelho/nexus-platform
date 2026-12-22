# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Cascaded backend: VAD -> STT -> LLM (the Nexus agent loop) -> streaming TTS.

STT, LLM and TTS are injected so any catalog model can be the brain and the speech
pieces can be local (Whisper/Piper) or remote. Tools run inside the LLM stage (the
agent loop), so this backend never emits ``tool_call``.

Barge-in: speech detected while the agent is talking cancels the running reply and
emits ``interrupt`` so the client can drop its playback buffer.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
import wave
from typing import AsyncIterator, Awaitable, Callable

from .base import VoiceConfig, VoiceEvent
from .sentences import SentenceChunker
from .vad import EnergyVad

log = logging.getLogger(__name__)

Stt = Callable[[bytes, int], Awaitable[str]]  # (pcm16, rate) -> text
Llm = Callable[[str], AsyncIterator[str]]  # user text -> text deltas
Tts = Callable[[str], Awaitable[bytes]]  # sentence -> PCM16 at config.sample_rate

_CHUNK = 960  # bytes per audio_out event (~20 ms at 24 kHz)


def wav_to_pcm(wav_bytes: bytes) -> tuple[bytes, int]:
    """Strip a WAV container (Piper output) to raw PCM16 mono + sample rate."""
    with wave.open(io.BytesIO(wav_bytes)) as w:
        return w.readframes(w.getnframes()), w.getframerate()


class CascadedBackend:
    def __init__(
        self,
        stt: Stt,
        llm: Llm,
        tts: Tts,
        vad: EnergyVad | None = None,
        filler: str = "",
        filler_after: float = 2.5,
    ) -> None:
        self._stt, self._llm, self._tts = stt, llm, tts
        # Spoken once when the agent is still silent after ``filler_after`` s (tool calls).
        self._filler, self._filler_after = filler, filler_after
        self._vad = vad
        self._q: asyncio.Queue[VoiceEvent | None] = asyncio.Queue()
        self._reply: asyncio.Task | None = None
        self._rate = 24000

    async def start(self, config: VoiceConfig) -> None:
        self._rate = config.sample_rate
        if self._vad is None:
            self._vad = EnergyVad(sample_rate=self._rate)

    async def push_audio(self, pcm: bytes) -> None:
        assert self._vad is not None
        for ev in self._vad.feed(pcm):
            if ev.kind == "start":
                if self._reply and not self._reply.done():
                    await self.interrupt()
            elif ev.kind == "end":
                self._reply = asyncio.create_task(self._turn(ev.pcm))

    async def submit_text(self, text: str) -> None:
        """Typed in the chat during the call: handled like a spoken sentence (it interrupts a reply in progress)."""
        text = text.strip()
        if not text:
            return
        if self._reply and not self._reply.done():
            await self.interrupt()
        self._reply = asyncio.create_task(self._turn(None, text=text))

    async def submit_tool_result(self, call_id: str, text: str, is_error: bool = False) -> None:
        return None  # tools run inside the agent loop

    async def events(self) -> AsyncIterator[VoiceEvent]:
        while True:
            ev = await self._q.get()
            if ev is None:
                return
            yield ev

    async def interrupt(self) -> None:
        task = self._reply
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            await self._q.put(VoiceEvent("interrupt"))

    async def close(self) -> None:
        task = self._reply
        if task and not task.done():
            task.cancel()
        self._q.put_nowait(None)

    async def _turn(self, utterance: bytes | None, text: str = "") -> None:
        filler: asyncio.Task | None = None
        try:
            t0 = time.monotonic()
            if utterance is not None:
                text = (await self._stt(utterance, self._rate)).strip()
            t_stt = time.monotonic() - t0
            if not text:
                return
            await self._q.put(VoiceEvent("transcript", text=text, role="user", final=True))
            chunker = SentenceChunker()
            spoken: list[str] = []
            t_llm = t_audio = None
            filler = (
                asyncio.create_task(self._filler_later()) if self._filler else None
            )
            async for delta in self._llm(text):
                if t_llm is None:
                    t_llm = time.monotonic() - t0
                for sentence in chunker.feed(delta):
                    spoken.append(sentence)
                    if filler:
                        filler.cancel()
                        filler = None
                    await self._speak(sentence)
                    if t_audio is None:
                        t_audio = time.monotonic() - t0
                        log.warning(
                            "[voice] latency stt=%.2fs first_token=%.2fs first_audio=%.2fs",
                            t_stt, t_llm, t_audio,
                        )
            for sentence in chunker.flush():
                spoken.append(sentence)
                await self._speak(sentence)
            await self._q.put(
                VoiceEvent("transcript", text=" ".join(spoken), role="assistant", final=True)
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — a failed turn is reported to the caller, never a crash
            log.warning("[voice] cascaded turn failed: %s", exc)
            await self._q.put(VoiceEvent("error", text=str(exc)))
        finally:
            if filler:
                filler.cancel()

    async def _filler_later(self) -> None:
        await asyncio.sleep(self._filler_after)
        await self._speak(self._filler)

    async def _speak(self, sentence: str) -> None:
        pcm = await self._tts(sentence)
        for i in range(0, len(pcm), _CHUNK):
            await self._q.put(VoiceEvent("audio_out", audio=pcm[i : i + _CHUNK]))
