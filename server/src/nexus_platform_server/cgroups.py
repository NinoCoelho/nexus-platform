# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A CPU quota per worker, using cgroup v2.

Thread settings only limit the libraries that read them, and a bug can ignore them; the
kernel's quota holds regardless. It needs the gateway's unit to be delegated and the gateway
in its own subgroup (``Delegate=cpu`` + ``DelegateSubgroup=gateway``). Anywhere else
(macOS, a desktop, an older unit) workers simply run uncapped."""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path("/sys/fs/cgroup")
PROC_SELF = Path("/proc/self/cgroup")
SUBGROUP = "gateway"  # must match DelegateSubgroup=; it is how the operator opts in
_PERIOD_US = 100_000


class WorkerCgroups:
    def __init__(self, cpus: float, *, root: Path = ROOT, proc_self: Path = PROC_SELF) -> None:
        self._cpus = cpus
        self._unit = self._find_unit(root, proc_self) if cpus > 0 else None

    @staticmethod
    def _find_unit(root: Path, proc_self: Path) -> Path | None:
        try:
            line = next(x for x in proc_self.read_text().splitlines() if x.startswith("0::"))
            own = root / line[3:].lstrip("/")
            if own.name != SUBGROUP:
                raise OSError(f"the gateway is not in a {SUBGROUP!r} subgroup")
            (own.parent / "cgroup.subtree_control").write_text("+cpu")
            return own.parent
        except (OSError, StopIteration) as e:
            log.info("workers run without a CPU quota: %s", e or "no cgroup v2")
            return None

    def _group(self, user_id: str) -> Path:
        assert self._unit is not None
        return self._unit / f"worker-{user_id}"

    def apply(self, user_id: str, pid: int) -> None:
        """Move a just-started worker into its own group. Never fails a spawn."""
        if self._unit is None:
            return
        try:
            group = self._group(user_id)
            group.mkdir(exist_ok=True)
            (group / "cpu.max").write_text(f"{int(self._cpus * _PERIOD_US)} {_PERIOD_US}")
            (group / "cgroup.procs").write_text(str(pid))
        except OSError:
            log.warning("could not cap the CPU of worker %s", user_id, exc_info=True)

    def remove(self, user_id: str) -> None:
        if self._unit is None:
            return
        # still busy (a child outliving the worker) is fine: the next spawn reuses it
        with contextlib.suppress(OSError):
            self._group(user_id).rmdir()
