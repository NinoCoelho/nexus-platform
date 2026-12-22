# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Energy-based endpointing (no model, no dependency).

The satellite already applies echo cancellation / noise suppression in the WebView,
so a simple RMS gate with a hangover is enough to find utterance boundaries.
Feed PCM16 mono chunks; get ``start`` when speech begins and ``(end, pcm)`` once
the speaker has been quiet for ``hangover_ms``.
"""

from __future__ import annotations

import array
import math
from dataclasses import dataclass


def rms(pcm: bytes) -> float:
    n = len(pcm) // 2
    if n == 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm[: n * 2])
    return math.sqrt(sum(s * s for s in samples) / n)


@dataclass
class VadEvent:
    kind: str  # "start" | "end"
    pcm: bytes = b""  # "end": the whole utterance


class EnergyVad:
    def __init__(
        self,
        sample_rate: int = 24000,
        threshold: float = 500.0,
        hangover_ms: int = 420,
        min_speech_ms: int = 150,
        preroll_ms: int = 200,
        max_utterance_ms: int = 0,
    ) -> None:
        # 0 = no cap. A meeting monologue never pauses long enough to end an utterance, and speech-to-text
        # wants bounded chunks, so the caller can ask for a cut every ``max_utterance_ms``.
        self._max = int(max_utterance_ms * sample_rate * 2 / 1000)
        self._bytes_per_ms = sample_rate * 2 / 1000
        self._threshold = threshold
        self._hangover = hangover_ms * self._bytes_per_ms
        self._min_speech = min_speech_ms * self._bytes_per_ms
        self._preroll_max = int(preroll_ms * self._bytes_per_ms)
        self._preroll = b""
        self._buf = bytearray()
        self._speaking = False
        self._voiced = 0.0
        self._quiet = 0.0

    def feed(self, chunk: bytes) -> list[VadEvent]:
        out: list[VadEvent] = []
        loud = rms(chunk) >= self._threshold
        if not self._speaking:
            if loud:
                self._speaking = True
                self._buf = bytearray(self._preroll + chunk)
                self._voiced = len(chunk)
                self._quiet = 0.0
                out.append(VadEvent("start"))
            else:
                self._preroll = (self._preroll + chunk)[-self._preroll_max :]
            return out
        self._buf += chunk
        if self._max and len(self._buf) >= self._max:
            out.append(VadEvent("end", bytes(self._buf)))
            self._buf = bytearray()
            self._voiced = 0.0
            self._quiet = 0.0
            return out
        if loud:
            self._voiced += len(chunk)
            self._quiet = 0.0
        else:
            self._quiet += len(chunk)
            if self._quiet >= self._hangover:
                self._speaking = False
                self._preroll = b""
                if self._voiced >= self._min_speech:
                    out.append(VadEvent("end", bytes(self._buf)))
                self._buf = bytearray()
        return out

    def flush(self) -> list[VadEvent]:
        """End of stream: whatever was being said still counts."""
        if self._speaking and self._voiced >= self._min_speech:
            ev = VadEvent("end", bytes(self._buf))
        else:
            ev = None
        self._speaking = False
        self._buf = bytearray()
        self._preroll = b""
        return [ev] if ev else []

    @property
    def speaking(self) -> bool:
        return self._speaking
