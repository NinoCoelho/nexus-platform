# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A live meeting: two audio channels in, transcript lines out.

``me`` is the user's microphone, ``others`` the system audio (the remote participants). Each channel has its own
voice-activity detector, so overlapping speech never mixes; finished utterances go through ONE speech-to-text
worker in order (the model is the bottleneck, not the order). Nothing here talks back: the meeting is listen-only.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable

from ..voice.vad import EnergyVad
from .clean import LiveFilter, has_speech
from .transcript import TranscriptFile

log = logging.getLogger(__name__)

Stt = Callable[[bytes, int], Awaitable[str]]
Emit = Callable[[dict], Awaitable[None]]

CHANNELS = ("me", "others")
_MAX_TEXT = 4000
_MAX_BACKLOG = 24  # utterances waiting for STT; past this the oldest are dropped (live beats complete)


class MeetingSession:
    def __init__(self, rate: int, stt: Stt, transcript: TranscriptFile, emit: Emit, client_stt: bool = False, language: str | None = None) -> None:
        self.rate = rate
        self._stt, self._tf, self._emit = stt, transcript, emit
        # client_stt: the satellite transcribes on the user's machine and sends text; no audio, no VAD here
        self.client_stt = client_stt
        self._vad = {} if client_stt else {c: EnergyVad(sample_rate=rate, hangover_ms=700, max_utterance_ms=25000) for c in CHANNELS}
        self._queue: asyncio.Queue[tuple[str, bytes, float] | None] = asyncio.Queue()
        self._t0 = time.monotonic()
        self._worker: asyncio.Task | None = None
        self.dropped = 0
        self.language = language  # None = unknown: no alphabet check
        self._filter = LiveFilter()

    @property
    def meeting_id(self) -> str:
        return self._tf.meeting_id

    def elapsed(self) -> float:
        return time.monotonic() - self._t0

    def start(self) -> None:
        self._worker = asyncio.create_task(self._run())

    async def push(self, channel: str, pcm: bytes) -> None:
        vad = self._vad.get(channel)
        if vad is None:
            return
        for ev in vad.feed(pcm):
            if ev.kind != "end":
                continue
            # when the utterance STARTED, not when STT finished: that is what the transcript shows
            at = max(0.0, self.elapsed() - len(ev.pcm) / (2 * self.rate))
            if self._queue.qsize() >= _MAX_BACKLOG:
                self._queue.get_nowait()
                self.dropped += 1
            self._queue.put_nowait((channel, ev.pcm, at))

    async def note(self, kind: str, text: str, label: str = "") -> None:
        self._tf.note(kind, text, self.elapsed(), label)
        await self._emit({"type": "note", "kind": kind, "text": text, "label": label, "at": round(self.elapsed(), 1)})

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            channel, pcm, at = item
            # silence, hiss or hum that slipped through the VAD is never sent to the model
            if not await asyncio.to_thread(has_speech, pcm, self.rate):
                continue
            try:
                text = (await self._stt(pcm, self.rate)).strip()
            except Exception as exc:  # noqa: BLE001 — one bad utterance must not end the meeting
                log.warning("[meeting] stt failed: %s", exc)
                await self._emit({"type": "error", "text": "stt"})
                continue
            await self.say(channel, text, at, len(pcm) / (2 * self.rate))

    async def say(self, channel: str, text: str, at: float, duration: float | None = None) -> None:
        """Files one finished utterance (from our own STT or, in client_stt mode, from the satellite's)."""
        text = (text or "").strip()[:_MAX_TEXT]
        if channel not in CHANNELS:
            return
        at = min(max(0.0, float(at)), self.elapsed() + 5.0)
        if not self._filter.accept(channel, text, at, self.language, duration):
            return
        who = self._tf.say(channel, text, at)
        await self._emit({"type": "transcript", "channel": channel, "speaker": who, "text": text, "at": round(at, 1)})

    async def close(self) -> None:
        """Drains what is already captured (the user pressed stop, not 'discard'), then files the transcript."""
        # flush a sentence still being said
        for c, vad in self._vad.items():
            for ev in vad.flush():
                self._queue.put_nowait((c, ev.pcm, max(0.0, self.elapsed() - len(ev.pcm) / (2 * self.rate))))
        self._queue.put_nowait(None)
        if self._worker:
            try:
                await asyncio.wait_for(self._worker, timeout=30)
            except asyncio.TimeoutError:
                self._worker.cancel()
        self._tf.close()
