# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""WorkerHandle — the user process's face for the control plane.

Live worker data (Popen, ephemeral token, UDS, active streams), the HTTP
client over the unix socket and the spawn readiness probe. No policy: whoever
decides to spawn/evict is the supervisor; this module only knows how to talk to a
worker that already exists.
"""

from __future__ import annotations

import asyncio
import subprocess
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

import httpx


@dataclass
class WorkerHandle:
    user_id: str
    proc: subprocess.Popen[bytes]
    token: str
    uds_path: str
    log_path: str
    client: httpx.AsyncClient
    started_at: float
    last_active: float = field(default_factory=time.monotonic)
    active_streams: int = 0
    # True only after /health answers. The handle is registered BEFORE (the worker
    # calls the gateway with the token while still booting), so whoever arrives during spawn
    # must not take it via ensure()'s fast path.
    ready: bool = False
    # (name, updated_at) of the credentials the worker holds in memory — None until the 1st reconciliation.
    cred_fingerprint: str | None = None
    # same idea for the admin-defined connections overlay (ids + updated_at of the entitled set).
    conn_fingerprint: str | None = None
    # shared-folder mounts (name -> path/role) the worker holds in memory.
    shared_fingerprint: str | None = None
    # skills other users shared by reference (name -> source dir)
    skills_fingerprint: str | None = None


def make_client(uds_path: str) -> httpx.AsyncClient:
    """HTTP client routed through the worker's unix socket.

    Dummy base_url: the UDS transport routes via the socket; without a base_url, every
    """
    return httpx.AsyncClient(
        base_url="http://worker",
        transport=httpx.AsyncHTTPTransport(uds=uds_path),
        timeout=httpx.Timeout(600.0),
        limits=httpx.Limits(max_connections=8),
    )


async def wait_ready(handle: WorkerHandle, timeout_secs: float) -> None:
    """Blocks until the worker's `/health` answers, or raises RuntimeError.

    Two failure paths, distinct messages (the log tail is the clue):
    the process died early, or never became ready within the timeout. The caller
    decides the cleanup — there is no supervisor state to repair here.
    """
    deadline = time.monotonic() + timeout_secs
    while time.monotonic() < deadline:
        if handle.proc.poll() is not None:
            tail = log_tail(handle)
            raise RuntimeError(f"worker exited early (rc={handle.proc.returncode}): {tail}")
        if Path(handle.uds_path).exists():
            try:
                resp = await handle.client.get("/health")
                if resp.status_code == 200:
                    return
            except Exception:
                pass
        await asyncio.sleep(0.5)
    raise RuntimeError("worker spawn timed out")


def log_tail(handle: WorkerHandle, max_bytes: int = 2000) -> str:
    try:
        data = Path(handle.log_path).read_bytes()[-max_bytes:]
        return data.decode("utf-8", "replace")
    except Exception:
        return ""


async def busy_with_turn(handle: WorkerHandle) -> bool:
    """Active turn in flight? (graceful drain — whoever evicts decides the rest)

    Queries the worker's recent sessions and the `/turn/active` probe. With no
    signal (slow worker, failing endpoint) the answer is YES — safe side:
    a worker with a running turn is never killed by a failed query.
    """
    try:
        resp = await handle.client.get("/sessions", params={"limit": 10}, timeout=5.0)
        sessions = resp.json() if resp.status_code == 200 else []
        if isinstance(sessions, dict):
            sessions = sessions.get("sessions", [])
        for session in sessions[:10]:
            sid = session.get("id") if isinstance(session, dict) else None
            if not sid:
                continue
            active = await handle.client.get(
                f"/chat/{urllib.parse.quote(str(sid))}/turn/active", timeout=5.0
            )
            if active.status_code == 200:
                data = active.json()
                if isinstance(data, dict) and data.get("running"):
                    return True
    except Exception:
        return True  # no signal ⇒ safe side: do not evict
    return False
