# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""PCM16 helpers (pure Python; ``audioop`` is gone in Python 3.13)."""

from __future__ import annotations

import array
import io
import wave


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def resample_pcm16(pcm: bytes, src: int, dst: int) -> bytes:
    """Linear-interpolation resample of mono PCM16 little-endian."""
    if src == dst or not pcm:
        return pcm
    n = len(pcm) // 2
    a = array.array("h")
    a.frombytes(pcm[: n * 2])
    out_n = max(1, n * dst // src)
    step = src / dst
    out = array.array("h", bytes(out_n * 2))
    last = n - 1
    for i in range(out_n):
        pos = i * step
        j = int(pos)
        if j >= last:
            out[i] = a[last]
        else:
            frac = pos - j
            out[i] = int(a[j] + (a[j + 1] - a[j]) * frac)
    return out.tobytes()
