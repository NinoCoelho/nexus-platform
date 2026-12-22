# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Scripted backend for tests and latency spikes (no network, no model)."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

from .base import VoiceConfig, VoiceEvent


class FakeBackend:
    def __init__(self, script: list[VoiceEvent]) -> None:
        self._script = script
        self._q: asyncio.Queue[VoiceEvent | None] = asyncio.Queue()
        self.received_audio: list[bytes] = []
        self.tool_results: list[tuple[str, str, bool]] = []
        self.interrupted = 0
        self.closed = False
        self.config: VoiceConfig | None = None

    async def start(self, config: VoiceConfig) -> None:
        self.config = config
        for ev in self._script:
            self._q.put_nowait(ev)

    async def push_audio(self, pcm: bytes) -> None:
        self.received_audio.append(pcm)

    async def submit_tool_result(self, call_id: str, text: str, is_error: bool = False) -> None:
        self.tool_results.append((call_id, text, is_error))

    async def events(self) -> AsyncIterator[VoiceEvent]:
        while True:
            ev = await self._q.get()
            if ev is None:
                return
            yield ev

    async def interrupt(self) -> None:
        self.interrupted += 1

    async def close(self) -> None:
        self.closed = True
        self._q.put_nowait(None)
