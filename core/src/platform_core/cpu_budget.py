# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Thread budget for the CPU-bound local models (fastembed/ONNX, faster-whisper).

Left alone, ONNX Runtime grabs every core and CTranslate2 picks its own default,
so on a shared server a bulk reindex or a transcription starves the gateway,
the LLM server and the other workers. Measured on a 12-vCPU Xeon: fastembed
scales ~linearly up to 6 threads and gets *slower* when oversubscribed
(1→1.7, 3→4.4, 6→7.7, 12→5.2 docs/s under a 6-CPU quota).

``resolve_threads(0)`` ("auto") therefore uses half the CPUs, capped at
``AUTO_CAP``. A positive configured value is honoured but never exceeds the
CPUs this process may actually use.
"""

from __future__ import annotations

import os

AUTO_CAP = 8


def cpu_count() -> int:
    """CPUs this process may use (affinity-aware where the OS supports it)."""
    try:
        return max(1, len(os.sched_getaffinity(0)))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return max(1, os.cpu_count() or 1)


def auto_threads() -> int:
    return max(1, min(AUTO_CAP, cpu_count() // 2))


def resolve_threads(configured: int | None) -> int:
    """Map a config value (0/None/negative = auto) to a concrete thread count."""
    if not configured or configured < 0:
        return auto_threads()
    return min(int(configured), cpu_count())
