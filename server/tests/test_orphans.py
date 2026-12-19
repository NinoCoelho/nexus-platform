# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Orphan reaper — SIGTERM alone was not enough live (2026-12-13).

A worker with a stuck SSE shuts down gracefully and WAITS: after `launchctl kickstart
-k` of the gateway, a worker survived with PPID 1. The reaper now escalates
SIGTERM → SIGKILL after a short grace period; the worker caps its own shutdown
(``timeout_graceful_shutdown=10``). Adopting an orphan is intentionally NOT done:
the ephemeral token already died, and an adopted worker would be irrevocable.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from nexus_platform_server.orphans import reap_orphans, reap_stray_pid_files


def _spawn_worker_stub(tmp_path: Path, name: str, *, ignores_term: bool) -> tuple[Path, subprocess.Popen]:
    """Real process: a well-behaved child dies on SIGTERM; a stubborn one ignores it.

    Returns the Popen: 'dead' must be checked via poll() — a dead child
    not yet reaped (zombie) responds to kill(0).
    """
    pid_file = tmp_path / f"{name}.pid"
    if ignores_term:
        body = (
            "import signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "time.sleep(60)\n"
        )
    else:
        body = "import time\ntime.sleep(60)\n"
    proc = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(body)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    pid_file.write_text(str(proc.pid), encoding="utf-8")
    return pid_file, proc


def _wait_gone(proc: subprocess.Popen, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return True
        time.sleep(0.1)
    return False


def test_reap_orphans_kills_stubborn_survivor(tmp_path: Path) -> None:
    """The live scenario: leftover pid file + a process that ignores SIGTERM."""
    pid_file, proc = _spawn_worker_stub(tmp_path, "u-stubborn", ignores_term=True)

    reap_orphans(tmp_path)

    assert _wait_gone(proc), "orphan survived the reaper (SIGTERM ignored)"
    assert not pid_file.exists()


def test_reap_orphans_kills_well_behaved_worker(tmp_path: Path) -> None:
    pid_file, proc = _spawn_worker_stub(tmp_path, "u-normal", ignores_term=False)

    reap_orphans(tmp_path)

    assert _wait_gone(proc)
    assert not pid_file.exists()


def test_reap_orphans_cleans_stale_sockets(tmp_path: Path) -> None:
    (tmp_path / "u1.sock").write_bytes(b"")
    reap_orphans(tmp_path)
    assert not (tmp_path / "u1.sock").exists()


def test_stray_reaper_skips_in_flight_and_live_pids(tmp_path: Path) -> None:
    flying_file, flying = _spawn_worker_stub(tmp_path, "flying", ignores_term=False)
    live_file, live = _spawn_worker_stub(tmp_path, "live", ignores_term=False)
    stray_file, stray = _spawn_worker_stub(tmp_path, "stray", ignores_term=False)

    reap_stray_pid_files(tmp_path, live_pids={live.pid}, in_flight={"flying"})

    # In-flight and registered ones survive; the periodic orphan dies.
    assert flying.poll() is None and live.poll() is None, (
        "in-flight spawn / live handle must not be killed"
    )
    assert _wait_gone(stray)
    assert not stray_file.exists()
    assert flying_file.exists() and live_file.exists()

    with __import__("contextlib").suppress(ProcessLookupError):
        os.kill(flying.pid, signal.SIGKILL)
    with __import__("contextlib").suppress(ProcessLookupError):
        os.kill(live.pid, signal.SIGKILL)


def test_no_pid_files_is_a_noop(tmp_path: Path) -> None:
    reap_orphans(tmp_path)  # dir without pid files — must not raise
    reap_stray_pid_files(tmp_path, live_pids=set(), in_flight=set())
