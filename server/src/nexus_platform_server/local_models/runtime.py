# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The one process that serves the model in use."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import sys
import time
from pathlib import Path

import httpx

_log = logging.getLogger(__name__)
IDLE_SECS = 900.0
_START_SECS = 60.0
_SWITCH_SECS = 600.0
_SETTLE_SECS = 3.0  # an address just handed out is about to be used


class RuntimeFailed(Exception):
    pass


class Runtime:
    """``endpoint()`` starts the process on demand; it leaves by itself when idle."""

    def __init__(self, log_file: Path, *, command: list[str] | None = None, idle_s: float = IDLE_SECS) -> None:
        self._log_file = log_file
        self._command = command or [sys.executable, "-P", str(Path(__file__).with_name("serve_mlx.py"))]
        self._idle_s = idle_s
        self._lock = asyncio.Lock()
        self._proc: asyncio.subprocess.Process | None = None
        self._folder: Path | None = None
        self._base = ""
        self._secret = ""
        self._handed_out = 0.0

    @property
    def serving(self) -> Path | None:
        return self._folder if self._alive() else None

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def endpoint(self, folder: Path, pythonpath: list[Path]) -> tuple[str, str]:
        """``(base_url, secret)`` of the process serving ``folder``."""
        async with self._lock:
            if self._alive() and self._folder != folder:
                await self._wait_idle()
                await self._stop()
            if not self._alive():
                await self._start(folder, pythonpath)
            self._handed_out = time.monotonic()
            return self._base, self._secret

    async def _start(self, folder: Path, pythonpath: list[Path]) -> None:
        env = {k: v for k in ("HOME", "TMPDIR", "LANG") if (v := os.environ.get(k))}
        env |= {
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": os.pathsep.join(map(str, pythonpath)),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self._log_file.parent.mkdir(parents=True, exist_ok=True)
        secret = secrets.token_urlsafe(32)
        with self._log_file.open("wb") as log:
            proc = await asyncio.create_subprocess_exec(
                *self._command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=log, env=env
            )
        self._proc = proc
        assert proc.stdin and proc.stdout
        hello = {"secret": secret, "name": folder.name, "model": str(folder), "idle_s": self._idle_s}
        try:
            proc.stdin.write(json.dumps(hello).encode() + b"\n")
            await proc.stdin.drain()
            line = await asyncio.wait_for(proc.stdout.readline(), _START_SECS)
            port = int(json.loads(line)["port"])
        except (OSError, ValueError, KeyError, TimeoutError) as exc:
            await self._stop()
            raise RuntimeFailed("the local model process did not start") from exc
        except BaseException:
            await self._stop()  # the request was cancelled halfway
            raise
        self._folder, self._base, self._secret = folder, f"http://127.0.0.1:{port}/v1", secret
        _log.info("local model process started for %s", folder.name)

    async def _wait_idle(self) -> None:
        deadline = time.monotonic() + _SWITCH_SECS
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            while self._alive() and time.monotonic() < deadline:
                active = 0
                with contextlib.suppress(httpx.HTTPError, ValueError, KeyError):
                    r = await client.get(
                        self._base.removesuffix("/v1") + "/status",
                        headers={"Authorization": f"Bearer {self._secret}"},
                    )
                    active = r.json()["active"]
                if not active and time.monotonic() - self._handed_out > _SETTLE_SECS:
                    return
                await asyncio.sleep(0.5)
        if self._alive():
            raise RuntimeFailed("another local model is still answering")

    async def _stop(self) -> None:
        proc, self._proc, self._folder = self._proc, None, None
        if proc is None or proc.returncode is not None:
            return
        if proc.stdin:
            proc.stdin.close()  # EOF = leave
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()

    async def stop(self) -> None:
        async with self._lock:
            await self._stop()
