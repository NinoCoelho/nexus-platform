# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""One background job at a time (backup, verify, restore staging), with pollable status."""

from __future__ import annotations

import datetime as _dt
import logging
import threading
import uuid
from collections.abc import Callable
from typing import Any

from .errors import BackupError

log = logging.getLogger(__name__)

Progress = Callable[[str, int], None]


class Jobs:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: dict[str, Any] = {}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._current)

    def start(self, kind: str, work: Callable[[Progress], Any]) -> dict[str, Any]:
        with self._lock:
            if self._current.get("state") == "running":
                raise BackupError("another backup or restore is already running")
            job = {
                "id": uuid.uuid4().hex,
                "kind": kind,
                "state": "running",
                "step": "",
                "value": 0,
                "started_at": _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds"),
                "error": "",
                "result": None,
            }
            self._current = job

        def progress(step: str, value: int) -> None:
            with self._lock:
                job.update(step=step, value=value)

        def run() -> None:
            try:
                result = work(progress)
            except (BackupError, OSError) as exc:
                with self._lock:
                    job.update(state="failed", error=str(exc))
            except Exception:  # noqa: BLE001 — the job must end; details go to the log only
                log.exception("backup job %s failed", kind)
                with self._lock:
                    job.update(state="failed", error="unexpected error, see the gateway log")
            else:
                with self._lock:
                    job.update(state="done", result=result)

        threading.Thread(target=run, name=f"backup-{kind}", daemon=True).start()
        return dict(job)
