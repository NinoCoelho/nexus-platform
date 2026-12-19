# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Orphan process reaper — pid files without a live owner.

Orphan workers are the worst state of the system: they consume host CPU/RAM and
serve a token the gateway has already forgotten (invariant no. 9 in spirit — nothing
accumulates across restarts). Two triggers, one rule: a pid file without a registered
handle dies.

* gateway boot (:func:`reap_orphans`) — everything left over from the restart;
* periodic sweep (:func:`reap_stray_pid_files`) — spawns that died in the
  middle, whose pid file was left behind.

**Adopting is not an option, it is intentional** (design decision): a
worker's state is ephemeral — the instance token died with the old gateway, the
sessions live in the user's SQLite and the gateway re-spawns on demand. An
"adopted" orphan worker would be a process serving a token nobody can
revoke.

Defect observed live (2026-12-13): after ``launchctl kickstart -k`` of the
gateway, a worker stayed alive with PPID 1. SIGTERM alone was not enough — the
worker's uvicorn shuts down gracefully and WAITS for open connections (an SSE stuck
without a timeout holds the shutdown forever). Now the reaper escalates
SIGTERM → SIGKILL after a short grace period (the same contract as the supervisor's
``_terminate``), and the worker caps graceful shutdown at 10s
(``timeout_graceful_shutdown``) — the two halves of the same fix.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import time
from pathlib import Path

log = logging.getLogger(__name__)

# SIGTERM → grace period → SIGKILL. An orphan has no value in an elegant drain: better
# 3s of grace than a process stuck forever.
_GRACE_SECS = 3.0


def reap_orphans(ipc_dir: Path) -> None:
    """Gateway restarted ⇒ old workers became orphans (tokens lost)."""
    if not ipc_dir.exists():
        return
    pairs: list[tuple[Path, int]] = []
    for pid_file in ipc_dir.glob("*.pid"):
        with contextlib.suppress(Exception):
            pairs.append((pid_file, int(pid_file.read_text(encoding="utf-8").strip())))
    _terminate_stale(pairs)
    for sock in ipc_dir.glob("*.sock"):
        sock.unlink(missing_ok=True)


def reap_stray_pid_files(
    ipc_dir: Path,
    *,
    live_pids: set[int],
    in_flight: set[str],
) -> None:
    """Kills workers whose pid file matches neither a handle nor an in-flight spawn.

    ``in_flight`` carries the user_ids with a spawn in progress — killing that
    process would mean killing the child the supervisor just spawned and is waiting for.
    """
    if not ipc_dir.exists():
        return
    pairs: list[tuple[Path, int]] = []
    for pid_file in ipc_dir.glob("*.pid"):
        uid = pid_file.stem
        if uid in in_flight:
            continue  # spawn in flight — do not kill
        with contextlib.suppress(Exception):
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            if pid not in live_pids:
                pairs.append((pid_file, pid))
    _terminate_stale(pairs)


def _terminate_stale(pairs: list[tuple[Path, int]]) -> None:
    """SIGTERM to all, a single grace period, SIGKILL on the survivors."""
    if not pairs:
        return
    for _path, pid in pairs:
        with contextlib.suppress(ProcessLookupError, OSError):
            os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + _GRACE_SECS
    while time.monotonic() < deadline and any(_alive(pid) for _path, pid in pairs):
        time.sleep(0.1)
    for pid_file, pid in pairs:
        if _alive(pid):
            log.warning("orphans: pid %d ignorou SIGTERM — SIGKILL", pid)
            with contextlib.suppress(ProcessLookupError, OSError):
                os.kill(pid, signal.SIGKILL)
        pid_file.unlink(missing_ok=True)


def _alive(pid: int) -> bool:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, 0)
        return True
    return False  # EPERM means alive, but pid files only leave from the host itself
