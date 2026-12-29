# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Web restore: the staged content is applied by the gateway itself, at boot.

The Admin writes a pending marker and the gateway re-executes itself; before any database
is opened the swap happens (no root, no extra service unit).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import engine, restore, settings
from .errors import BackupError

log = logging.getLogger(__name__)

RESTART_EXIT_CODE = 75  # standalone app: "relaunch me" (not a crash)
PAUSE_FILE = "schedulers-paused"
REPORT_FILE = "backup-restore-report.json"
_PENDING = "pending.json"


def schedulers_paused(home: Path) -> bool:
    return (home / PAUSE_FILE).exists()


def request_apply(home: Path, options: dict[str, Any]) -> None:
    pending = home / restore._WORK / _PENDING
    if not (pending.parent / "plan.json").exists():
        raise BackupError("nothing staged to restore")
    pending.write_text(json.dumps(options), encoding="utf-8")


def read_report(home: Path) -> dict[str, Any] | None:
    try:
        return json.loads((home / REPORT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def apply_pending(home: Path) -> bool:
    """Runs a requested restore. True when the home content changed."""
    home = home.resolve()
    work = home / restore._WORK
    pending, journal = work / _PENDING, work / "journal.json"
    if not pending.exists() and not journal.exists():
        return False
    # nothing else may be serving or backing up this home while files move
    with _exclusive_home(home), engine.job_lock(home, wait=True):
        if not pending.exists():  # crashed mid-swap: put the previous content back
            restore._Moves(journal).undo()
            return False
        return _apply_requested(home, pending)


@contextlib.contextmanager
def _exclusive_home(home: Path, wait_s: float = 120.0) -> Iterator[None]:
    """The event producer holds the home shared for the length of one poll pass: wait it out."""
    deadline = time.monotonic() + wait_s
    while True:
        lock = restore.gateway_lock(home, exclusive=True)
        try:
            lock.__enter__()
            break
        except BackupError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def restore_pending(home: Path) -> bool:
    """A restore was requested or is half done: nothing may write into the home."""
    work = home / restore._WORK
    return (work / _PENDING).exists() or (work / "journal.json").exists()


def _apply_requested(home: Path, pending: Path) -> bool:
    options = json.loads(pending.read_text(encoding="utf-8"))
    pending.unlink()  # at most once: a crash here must not loop on every boot
    try:
        report = restore.apply(
            home,
            revoke_sessions=bool(options.get("revoke_sessions")),
            keep=tuple(Path(p) for p in options.get("keep", [])),
        )
        if options.get("pause_schedulers"):
            (home / PAUSE_FILE).touch()
            # a drill copy must never write into (or prune) the original's backups
            cfg = settings.load(home)
            cfg.instance_id = secrets.token_hex(8)
            settings.save(home, cfg)
    except Exception as exc:  # noqa: BLE001 — rolled back; keep serving the previous content
        log.exception("restore failed and was rolled back")
        report = {"ok": False, "error": str(exc)}
    else:
        report["ok"] = True
        _load_secrets_env(home)
    (home / REPORT_FILE).write_text(json.dumps(report), encoding="utf-8")
    return bool(report["ok"])


def _load_secrets_env(home: Path) -> None:
    """The launcher sourced the previous ``secrets.env``; pick up the restored one."""
    try:
        lines = (home / "secrets.env").read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        name, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and name and not name.startswith("#"):
            os.environ[name.strip()] = value.strip().strip("\"'")


class RefuseWhileRestarting:
    """Plain ASGI (no buffering of streamed responses): 503 for everything but /healthz
    once a restore was accepted, including WebSockets."""

    def __init__(self, app: Any, state: Any) -> None:
        self.app, self.state = app, state

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if not self.state.restarting or scope.get("path") == "/healthz":
            await self.app(scope, receive, send)
        elif scope["type"] == "http":
            body = b'{"detail": "restarting", "code": "restarting"}'
            headers = [(b"content-type", b"application/json")]
            await send({"type": "http.response.start", "status": 503, "headers": headers})
            await send({"type": "http.response.body", "body": body})
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1012})
        else:
            await self.app(scope, receive, send)


def reexec() -> None:
    """Replaces this process with a fresh gateway (same PID, same arguments)."""
    if os.environ.get("NEXUS_PLATFORM_EDITION") == "standalone":
        # the Mac app relaunches it: only the app can hand over a new launch secret
        os._exit(RESTART_EXIT_CODE)
    os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])
