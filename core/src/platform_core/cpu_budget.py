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

import math
import os
from pathlib import Path

AUTO_CAP = 8
_CGROUP_ROOT = Path("/sys/fs/cgroup")
_PROC_SELF = Path("/proc/self/cgroup")


def _quota_cpus() -> int | None:
    """The tightest cgroup v2 ``cpu.max`` on the way to the root, in CPUs.

    A quota does not change the affinity mask, so without this a thread pool
    would be sized for the whole host and then throttled.
    """
    try:
        line = next(x for x in _PROC_SELF.read_text().splitlines() if x.startswith("0::"))
    except (OSError, StopIteration):
        return None
    group = _CGROUP_ROOT / line[3:].lstrip("/")
    limits: list[float] = []
    for level in (group, *group.parents):
        try:
            quota, period = (level / "cpu.max").read_text().split()
            if quota != "max":
                limits.append(int(quota) / int(period))
        except (OSError, ValueError):
            pass
        if level == _CGROUP_ROOT:
            break
    return max(1, math.floor(min(limits))) if limits else None


def cpu_count() -> int:
    """CPUs this process may use (affinity and cgroup quota, where the OS has them)."""
    try:
        cpus = len(os.sched_getaffinity(0))  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 1
    quota = _quota_cpus()
    return max(1, min(cpus, quota) if quota else cpus)


def auto_threads() -> int:
    return max(1, min(AUTO_CAP, cpu_count() // 2))


def resolve_threads(configured: int | None) -> int:
    """Map a config value (0/None/negative = auto) to a concrete thread count."""
    if not configured or configured < 0:
        return auto_threads()
    return min(int(configured), cpu_count())
