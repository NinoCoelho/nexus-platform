# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Standalone edition: the whole platform inside the Mac app, for one local user.

``python -m nexus_platform_server.standalone`` is started by the app
(``satellite/src-tauri/src/local_gateway.rs``). Protocol:

  stdin   first line = the launch secret; EOF = the app is gone, shut down
  stdout  one JSON line: ``{"ready": true, "port": N}`` or ``{"error": code, "detail": ...}``
  exit    ``boot.RESTART_EXIT_CODE`` = relaunch (a restore was requested)

The policy lives in code, not in ``platform.toml``: restoring a backup cannot turn server
features back on.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import json
import logging
import os
import secrets
import socket
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .config import PlatformConfig

log = logging.getLogger(__name__)

PLAN_ID = "plan-standalone"
SESSION_AGENT = "Nexus standalone app"
LOCAL_EMAIL = "local@nexus.invalid"
BRIDGE_TOOLS = [
    "terminal", "terminal_job", "filesystem", "browser", "site_credentials",
    "agent_delegate", "delegate_status", "net_check", "sys_check",
    "desktop_observe", "desktop_act",
]
PLAN_FLAGS: dict[str, Any] = {
    "can_satellite": True,
    "can_voice": True,
    "can_workflows": True,
    "can_dashboards": True,
    "can_desktop": True,
    "can_personal_mcp": True,
    "can_extension": False,
    "can_ios": False,
    "can_m365": False,
    "can_google": False,
    "can_yolo_session": False,
    "can_yolo_jobs": False,
}
_NEVER_IDLE_SECS = 10 * 365 * 86400
_KEEPALIVE_SECS = 30
_BACKUP_TICK_SECS = 600


class NotSingleUser(RuntimeError):
    """The data folder belongs to a multi-user server."""


def harden(config: PlatformConfig) -> PlatformConfig:
    return dataclasses.replace(
        config,
        edition="standalone",
        public_url=None,
        terminal_enabled=False,  # Docker sandbox: commands run through the built-in satellite
        bridge_tools=list(BRIDGE_TOOLS),
        worker_idle_secs=_NEVER_IDLE_SECS,  # workflow triggers and schedules live in the worker
    )


# --- the only user -----------------------------------------------------------


def local_user(store: Any) -> dict[str, Any]:
    return store.list_users()[0]


def ensure_local_user(platform: Any) -> dict[str, Any]:
    """Creates the account on the first start; re-applies the plan on every start."""
    store = platform.store
    if store.count_users() > 1:
        raise NotSingleUser("this data folder has more than one user")
    if store.count_users() == 0:
        # nobody ever learns this password: sessions come from /auth/local/session
        platform.auth.bootstrap_master(LOCAL_EMAIL, secrets.token_urlsafe(48))
    flags = json.dumps(PLAN_FLAGS)
    if store.get_plan(PLAN_ID) is None:
        store.create_plan(PLAN_ID, "standalone", None, 100, 0, 0, "pool", flags)
    else:
        store.update_plan(PLAN_ID, flags_json=flags)
    user = local_user(store)
    store.set_user_group(user["id"], PLAN_ID)
    return local_user(store)


# --- request guard -----------------------------------------------------------

_LOCAL_HOSTS = {"127.0.0.1", "localhost"}
_OFF = (
    "/auth/bootstrap", "/auth/login", "/auth/accept", "/auth/reset", "/auth/password",
    "/auth/oidc", "/auth/restore", "/admin/update", "/admin/offboarding", "/admin/identity",
    "/admin/sharepoint", "/admin/m365", "/m365",
    "/admin/google", "/google", "/mobile", "/ext", "/api/handover", "/admin/event-queue",
)
_READ_ONLY = (
    "/admin/users", "/admin/invites", "/admin/groups", "/admin/plans",
    "/api/shared-folders", "/api/shared-skills", "/api/shared-access-requests",
)


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def blocked(method: str, path: str) -> bool:
    if _under(path, _OFF):
        return True
    return method not in ("GET", "HEAD") and _under(path, _READ_ONLY)


class StandaloneGuard:
    """Plain ASGI: refuses multi-user routes, and any Host that is not this Mac (a web page
    that rebinds its DNS name to 127.0.0.1 still sends its own Host)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        host = dict(scope["headers"]).get(b"host", b"").decode("latin-1").rsplit(":", 1)[0]
        if host in _LOCAL_HOSTS and not blocked(scope.get("method", "GET"), scope["path"]):
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            body = b'{"detail": "not available in this edition", "code": "not_in_standalone"}'
            headers = [(b"content-type", b"application/json")]
            await send({"type": "http.response.start", "status": 403, "headers": headers})
            await send({"type": "http.response.body", "body": body})


# --- background --------------------------------------------------------------


async def background(platform: Any) -> None:
    """Keeps the worker up (it owns schedules and triggers) and ticks scheduled backups:
    there is no systemd timer here."""
    from .backup import runner

    user_id = local_user(platform.store)["id"]
    elapsed = _BACKUP_TICK_SECS
    while True:
        try:
            if not platform.supervisor.closing:
                await platform.supervisor.ensure(user_id)
        except Exception:  # noqa: BLE001 — retried on the next lap
            log.exception("standalone: worker did not start")
        if elapsed >= _BACKUP_TICK_SECS:
            elapsed = 0
            try:
                await asyncio.to_thread(runner.run_if_due, Path(platform.config.data_dir))
            except Exception:  # noqa: BLE001 — the failure is recorded by the runner
                log.exception("standalone: scheduled backup failed")
        await asyncio.sleep(_KEEPALIVE_SECS)
        elapsed += _KEEPALIVE_SECS


# --- process -----------------------------------------------------------------


def _claim_stdio() -> tuple[Any, Any]:
    """Private copies of the app's pipes: workers inherit fds 0 and 1, and must not be able to
    read from the app or write into the protocol."""
    stdin, stdout = os.fdopen(os.dup(0), "rb", buffering=0), os.fdopen(os.dup(1), "w")
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    return stdin, stdout


def _read_line(stream: Any) -> str:
    line = b""
    while not line.endswith(b"\n") and len(line) < 512:
        char = stream.read(1)
        if not char:
            break
        line += char
    return line.decode("ascii", "replace").strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    stdin, stdout = _claim_stdio()

    def say(**message: Any) -> None:
        with contextlib.suppress(OSError):
            print(json.dumps(message), file=stdout, flush=True)

    secret = _read_line(stdin)
    if len(secret) < 32:
        say(error="no_secret", detail="launch secret missing")
        return 2
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", args.port))
    except OSError as exc:
        say(error="port_in_use", detail=str(exc))
        return 3
    port = sock.getsockname()[1]
    os.environ["NEXUS_PLATFORM_EDITION"] = "standalone"
    os.environ["NEXUS_PLATFORM_GATEWAY_URL"] = f"http://127.0.0.1:{port}"

    import uvicorn

    from .app import create_app

    try:
        app = create_app()
    except NotSingleUser as exc:
        say(error="not_single_user", detail=str(exc))
        return 4
    except Exception as exc:  # noqa: BLE001 — the app shows it; the log has the traceback
        log.exception("standalone: gateway failed to start")
        say(error="start_failed", detail=str(exc))
        return 5
    app.state.platform.local_secret = secret

    class Server(uvicorn.Server):
        async def startup(self, sockets: Any = None) -> None:
            await super().startup(sockets=sockets)
            if self.started:
                say(ready=True, port=port)

    server = Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=3))

    def wait_for_app_exit() -> None:
        while stdin.read(1024):
            pass
        server.should_exit = True
        # a hung shutdown must not leave a gateway behind without its app
        killer = threading.Timer(15, os._exit, args=(0,))
        killer.daemon = True
        killer.start()

    threading.Thread(target=wait_for_app_exit, daemon=True).start()
    server.run(sockets=[sock])
    return 0


if __name__ == "__main__":
    sys.exit(main())
