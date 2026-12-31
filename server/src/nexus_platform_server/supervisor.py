# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""WorkerSupervisor — on-demand spawn, single-flight, ephemeral token,
graceful drain, idle eviction + LRU (invariants no. 6 and no. 9).

Gateway↔worker IPC is a per-user UDS (never a TCP port): the worker brings up the full
nexus app (HOME redirected) listening on `<data>/ipc/<uid>.sock`;
the gateway proxies HTTP/SSE through that socket.

The spawn env assembly, the plan capabilities (§14.1), the entitled credentials
(§7.1), the org skills (§7) and the handle/readiness of the live process live
in sibling modules: `spawn_env`, `capabilities`, `org_skills` and
`worker_handle`. What stays here is the process policy: when to be born, when to
die, what must never be left orphaned.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .capabilities import (  # re-export: public contract of the supervisor
    SATELLITE_CAPABILITY,
    capability_env,
    capability_state_path,
    plan_flags,
    write_capability_state,
)
from .cgroups import WorkerCgroups
from .config import PlatformConfig
from .db import PlatformStore
from .org_skills import sync_org_skills
from .orphans import reap_orphans, reap_stray_pid_files
from .spawn_env import (
    build_worker_env,
    capability_snapshot,
    entitled_connection_overlay,
    entitled_credential_values,
    host_state,
)
from .worker_handle import WorkerHandle, busy_with_turn, make_client, wait_ready

log = logging.getLogger(__name__)

__all__ = [
    "SATELLITE_CAPABILITY",
    "WorkerHandle",
    "WorkerSupervisor",
    "capability_env",
    "capability_state_path",
    "plan_flags",
    "secrets_eq",
    "write_capability_state",
]


class OffboardedUserError(RuntimeError):
    """Raised when a worker is requested for an ``offboarded`` account outside the
    handover service (the only caller allowed to pass ``allow_offboarded=True``)."""


# An offboarded account's worker exists only to serve handover reads: it is evicted
# after this much idle time instead of the regular ``worker_idle_secs``.
_OFFBOARDED_IDLE_SECS = 300.0


class WorkerSupervisor:
    closing = False  # set while restarting to apply a restore

    def __init__(
        self,
        config: PlatformConfig,
        store: PlatformStore,
        *,
        satellite_status: Callable[[str], bool] | None = None,
    ) -> None:
        self._config = config
        self._store = store
        # Injected by the app: ``relay_hub.user_devices_connected`` → bool.
        # Absent = no satellite (the worker never declares the capability).
        self._satellite_status = satellite_status
        self._cgroups = WorkerCgroups(config.worker_cpus)
        self._locks: dict[str, asyncio.Lock] = {}
        self._workers: dict[str, WorkerHandle] = {}
        self._sweep_task: asyncio.Task | None = None

    # --- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        reap_orphans(self._config.ipc_dir)
        self._sweep_task = asyncio.create_task(self._sweep_loop())

    async def shutdown(self) -> None:
        if self._sweep_task:
            self._sweep_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sweep_task
        for handle in list(self._workers.values()):
            await self._terminate(handle)

    def _cred_fingerprint(self, user_id: str) -> str | None:
        """Cheap fingerprint of the entitled set (id + updated_at), without decrypting."""
        user = self._store.get_user(user_id)
        if user is None:
            return None
        rows = self._store.resolve_credentials_for_user(user)
        stamp = "|".join(sorted(f"{r['id']}:{r['updated_at']}" for r in rows))
        return hashlib.sha256(stamp.encode("utf-8")).hexdigest()

    async def _reconcile_credentials(self, handle: WorkerHandle) -> None:
        """Keeps the worker's in-memory credentials equal to what is entitled in the DB.

        The worker is long-lived; creating/changing/revoking/granting a credential after
        the spawn arrives here on the next request, without restarting or writing a secret to
        disk. Best-effort: failure is logged and the turn proceeds.
        """
        try:
            fp = self._cred_fingerprint(handle.user_id)
            if fp is None or fp == handle.cred_fingerprint:
                return
            values = entitled_credential_values(self._config, self._store, handle.user_id)
            resp = await handle.client.put("/internal/credentials", json={"values": values}, timeout=5.0)
            if resp.status_code == 200:
                handle.cred_fingerprint = fp
            else:
                log.warning("credentials: push to worker failed (user %s): HTTP %s", handle.user_id, resp.status_code)
        except Exception:
            log.exception("credentials: failed to sync the worker (user %s)", handle.user_id)


    def _conn_fingerprint(self, user_id: str) -> str | None:
        user = self._store.get_user(user_id)
        if user is None:
            return None
        from .connections import fingerprint

        return fingerprint(self._store.resolve_connections_for_user(user))

    async def _reconcile_connections(self, handle: WorkerHandle) -> None:
        """Pushes the admin-defined connections overlay when the entitled set changed.

        Same contract as credentials: best-effort, memory-only, never blocks the turn.
        """
        try:
            fp = self._conn_fingerprint(handle.user_id)
            if fp is None or fp == handle.conn_fingerprint:
                return
            overlay = entitled_connection_overlay(self._config, self._store, handle.user_id)
            resp = await handle.client.put("/internal/connections", json={"servers": overlay}, timeout=30.0)
            if resp.status_code == 200:
                handle.conn_fingerprint = fp
            else:
                log.warning("connections: push to worker failed (user %s): HTTP %s", handle.user_id, resp.status_code)
        except Exception:
            log.exception("connections: failed to sync the worker (user %s)", handle.user_id)

    def _shared_overlay(self, user_id: str) -> dict[str, dict[str, str]] | None:
        from . import shared_folders as SF

        user = self._store.get_user(user_id)
        if user is None:
            return None
        return SF.mount_overlay(self._config.data_dir, self._store, user)

    async def _reconcile_shared_mounts(self, handle: WorkerHandle) -> None:
        """Pushes the shared-folder mounts when the user's grants changed (memory-only, best-effort)."""
        from . import shared_folders as SF

        try:
            overlay = self._shared_overlay(handle.user_id)
            if overlay is None:
                return
            fp = SF.fingerprint(overlay)
            if fp == handle.shared_fingerprint:
                return
            resp = await handle.client.put("/internal/shared-mounts", json={"mounts": overlay}, timeout=30.0)
            if resp.status_code == 200:
                handle.shared_fingerprint = fp
            else:
                log.warning("shared mounts: push failed (user %s): HTTP %s", handle.user_id, resp.status_code)
        except Exception:
            log.exception("shared mounts: failed to sync the worker (user %s)", handle.user_id)

    def _skills_overlay(self, user_id: str) -> dict[str, dict[str, str]] | None:
        from . import shared_skills as SS

        user = self._store.get_user(user_id)
        return None if user is None else SS.source_overlay(self._store, user)

    async def _reconcile_shared_skills(self, handle: WorkerHandle) -> None:
        from . import shared_skills as SS

        try:
            overlay = self._skills_overlay(handle.user_id)
            if overlay is None:
                return
            fp = SS.fingerprint(overlay)
            if fp == handle.skills_fingerprint:
                return
            resp = await handle.client.put("/internal/shared-skills", json={"skills": overlay}, timeout=30.0)
            if resp.status_code == 200:
                handle.skills_fingerprint = fp
            else:
                log.warning("shared skills: push failed (user %s): HTTP %s", handle.user_id, resp.status_code)
        except Exception:
            log.exception("shared skills: failed to sync the worker (user %s)", handle.user_id)

    async def resync_shared_skills(self) -> None:
        for handle in list(self._workers.values()):
            if handle.ready and handle.proc.poll() is None:
                await self._reconcile_shared_skills(handle)

    async def resync_org_skills(self) -> None:
        """Promote/access/demote/group move: materialize org skills in every live
        worker's home and make it reload its registry now (otherwise the skill is
        listed by the gateway but the worker says "no such skill" until respawn)."""
        for handle in list(self._workers.values()):
            if not (handle.ready and handle.proc.poll() is None):
                continue
            try:
                user = self._store.get_user(handle.user_id)
                if not user:
                    continue
                sync_org_skills(self._config, self._store, handle.user_id, str(user["home_path"]))
                await handle.client.post("/internal/reload-skills", timeout=30.0)
            except Exception:
                log.exception("org skills: failed to resync the worker (user %s)", handle.user_id)

    async def resync_shared_mounts(self) -> None:
        """A grant changed: re-sync every live worker now (fingerprints skip the unaffected)."""
        for handle in list(self._workers.values()):
            if handle.ready and handle.proc.poll() is None:
                await self._reconcile_shared_mounts(handle)

    async def resync_connections(self) -> None:
        """Admin changed a connection/grant: re-sync every live worker now."""
        for handle in list(self._workers.values()):
            if handle.ready and handle.proc.poll() is None:
                await self._reconcile_connections(handle)

    # --- spawn / ensure ------------------------------------------------------
    def _is_offboarded(self, user_id: str) -> bool:
        user = self._store.get_user(user_id)
        return bool(user and user.get("status") == "offboarded")

    async def ensure(self, user_id: str, *, allow_offboarded: bool = False) -> WorkerHandle:
        """``allow_offboarded`` is INTERNAL: only ``offboarding.py`` (read-only handover)
        passes it. Every user-facing path (proxy, hooks, sessions, skills) leaves it
        False, so an offboarded account never gets a worker through normal use."""
        if self.closing:  # a restore is about to swap the home: no new worker
            raise OffboardedUserError("the gateway is restarting to restore a backup")
        if not allow_offboarded and self._is_offboarded(user_id):
            raise OffboardedUserError(f"account {user_id!r} is offboarded")
        handle = self._workers.get(user_id)
        if handle and handle.ready and handle.proc.poll() is None:
            await self._reconcile_credentials(handle)
            await self._reconcile_connections(handle)
            await self._reconcile_shared_mounts(handle)
            await self._reconcile_shared_skills(handle)
            return handle
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        async with lock:  # single-flight per user_id
            handle = self._workers.get(user_id)
            if handle and handle.proc.poll() is None:
                return handle
            if handle:
                # Cleanup of a dead handle INSIDE the single-flight: outside it, a
                # race with the sweep (terminate→await→cleanup) erased the
                # record of the freshly spawned worker — the 401 mode of the
                # test_worker_idle_eviction flake.
                await self._cleanup(handle)
            return await self._spawn(user_id)

    def _capability_env(self, user_id: str, user: dict[str, Any]) -> dict[str, str]:
        """§14.1 — capabilities this worker may offer (plan + relay + bridge)."""
        env, _disabled = capability_snapshot(
            self._config, self._store, user_id, user, self._satellite_status
        )
        return env

    def refresh_capability_state(self, user_id: str) -> None:
        """Rewrite a running worker's live capability state (relay hook, API).

        Called when the user's satellite connects/disconnects AND when a skill
        override changes (§14.1): both live facts ride the same file. The
        worker holds its env from the spawn, so the file is the only channel
        that can change under it; the next turn's catalog read picks it up.
        Best-effort: no worker, unknown user or an IO error must never break
        the relay.
        """
        try:
            user = self._store.get_user(user_id)
            if not user:
                return
            path = capability_state_path(user["home_path"])
            if not path.parent.is_dir():
                return  # worker never came up — the next spawn writes it
            env, disabled = capability_snapshot(
                self._config, self._store, user_id, user, self._satellite_status
            )
            write_capability_state(
                path, env, disabled_skills=disabled, extra=host_state(self._store, user)
            )
        except Exception:
            log.exception("capabilities: failed to update the live state (user %s)", user_id)

    async def _spawn(self, user_id: str) -> WorkerHandle:
        user = self._store.get_user(user_id)
        if not user:
            raise RuntimeError(f"unknown user {user_id!r}")
        self._config.ipc_dir.mkdir(parents=True, exist_ok=True)
        self._config.socket_dir.mkdir(parents=True, exist_ok=True)
        uds_path = str(self._config.socket_dir / f"{user_id}.sock")
        log_path = str(self._config.ipc_dir / f"{user_id}.log")
        pid_path = Path(self._config.ipc_dir / f"{user_id}.pid")
        Path(uds_path).unlink(missing_ok=True)
        token = os.urandom(32).hex()  # ephemeral — dies with the eviction
        # before the env: if something changes during the spawn, the next ensure() reconciles
        cred_fp = self._cred_fingerprint(user_id)
        conn_fp = self._conn_fingerprint(user_id)
        from . import shared_folders as _SF

        _shared = self._shared_overlay(user_id)
        shared_fp = _SF.fingerprint(_shared) if _shared is not None else None
        from . import shared_skills as _SS

        _skills = self._skills_overlay(user_id)
        skills_fp = _SS.fingerprint(_skills) if _skills is not None else None
        env = build_worker_env(
            self._config,
            self._store,
            user_id,
            user,
            uds_path=uds_path,
            token=token,
            satellite_status=self._satellite_status,
        )
        sync_org_skills(self._config, self._store, user_id, str(user["home_path"]))
        self._config.cache_dir.mkdir(parents=True, exist_ok=True)
        log_file = open(log_path, "wb")  # noqa: SIM115 — vive enquanto o worker vive
        proc = subprocess.Popen(
            [sys.executable, "-m", "nexus_platform_worker"],
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            cwd=str(Path(__file__).resolve().parents[3]),
        )
        pid_path.write_text(str(proc.pid), encoding="utf-8")
        self._cgroups.apply(user_id, proc.pid)  # threads started from here on inherit it
        handle = WorkerHandle(
            user_id=user_id,
            proc=proc,
            token=token,
            uds_path=uds_path,
            log_path=log_path,
            client=make_client(uds_path),
            started_at=time.monotonic(),
            cred_fingerprint=cred_fp,
            conn_fingerprint=conn_fp,
            shared_fingerprint=shared_fp,
            skills_fingerprint=skills_fp,
        )
        self._workers[user_id] = handle
        try:
            await wait_ready(handle, self._config.spawn_timeout_secs)
        except RuntimeError:
            # Same two paths as before: early exit (already dead → cleanup only)
            # and timeout (alive → terminate before cleanup). Never a worker serving
            # half-ready turns.
            if handle.proc.poll() is None:
                await self._terminate(handle)
            await self._cleanup(handle)
            raise
        handle.ready = True
        return handle

    # --- ephemeral token -------------------------------------------------------
    def get_by_token(self, token: str) -> WorkerHandle | None:
        for handle in self._workers.values():
            if secrets_eq(handle.token, token) and handle.proc.poll() is None:
                return handle
        return None

    # --- uso -----------------------------------------------------------------
    def running(self, user_id: str) -> bool:
        """A live worker exists (asking never starts one)."""
        handle = self._workers.get(user_id)
        return handle is not None and handle.proc.poll() is None

    def live(self) -> list[tuple[str, WorkerHandle]]:
        """Workers ready right now. Using one of these handles does not count as activity."""
        return [(uid, h) for uid, h in list(self._workers.items()) if h.ready and h.proc.poll() is None]

    def touch(self, handle: WorkerHandle) -> None:
        handle.last_active = time.monotonic()

    # --- eviction ---------------------------------------------------------------
    async def _sweep_loop(self) -> None:
        while True:
            await asyncio.sleep(self._config.sweep_secs)
            try:
                await self._sweep_once()
            except Exception:
                continue

    async def _sweep_once(self) -> None:
        now = time.monotonic()
        # limpa workers mortos
        for user_id, handle in list(self._workers.items()):
            if handle.proc.poll() is not None:
                await self._cleanup(handle)
        # periodic reaper: orphan workers of dead gateways (pid files with no
        # registered handle) — keeps processes from piling up across restarts
        reap_stray_pid_files(
            self._config.ipc_dir,
            live_pids={h.proc.pid for h in self._workers.values()},
            in_flight=set(self._locks),
        )
        # idle eviction with graceful drain
        keep: set[str] | None = None  # owners of a published dashboard (lazy, 1 query/sweep)
        for user_id, handle in list(self._workers.items()):
            idle = now - handle.last_active
            limit = self._config.worker_idle_secs
            if self._is_offboarded(user_id):
                limit = min(limit, _OFFBOARDED_IDLE_SECS)  # handover-only worker
            if idle < limit or handle.active_streams > 0:
                continue
            if self._config.keep_alive_published_dashboards:
                if keep is None:
                    keep = self._published_owners()
                if user_id in keep:
                    continue  # the owner's worker rebuilds the TVs' snapshot
            if (self._config.keep_alive_connected_satellites and self._satellite_status is not None
                    and not self._is_offboarded(user_id) and self._satellite_status(user_id)):
                continue  # schedules live in the worker and notify that computer
            if await busy_with_turn(handle):
                continue
            await self._terminate(handle)
            await self._cleanup(handle)
        # teto global + LRU
        excess = len(self._workers) - self._config.worker_cap
        if excess > 0:
            by_lru = sorted(
                self._workers.values(),
                key=lambda h: h.last_active,
            )
            for handle in by_lru[:excess]:
                if handle.active_streams > 0:
                    continue
                if self._config.keep_alive_published_dashboards and handle.user_id in (
                    self._published_owners()
                ):
                    log.warning(
                        "worker cap (%s) exceeded: dropping the worker of %s even with"
                        " a published dashboard (snapshot stays frozen until next use)",
                        self._config.worker_cap, handle.user_id,
                    )
                if await busy_with_turn(handle):
                    continue
                await self._terminate(handle)
                await self._cleanup(handle)

    def _published_owners(self) -> set[str]:
        try:
            # never keep an offboarded owner's worker alive for a dashboard
            return {
                uid for uid in self._store.published_dashboard_owners()
                if not self._is_offboarded(uid)
            }
        except Exception:
            log.exception("keep-alive: failed to query published dashboards")
            return set()

    async def _terminate(self, handle: WorkerHandle) -> None:
        if handle.proc.poll() is None:
            send_signal = getattr(handle.proc, "send_signal", None)
            if callable(send_signal):
                with contextlib.suppress(ProcessLookupError):
                    send_signal(signal.SIGTERM)
            for _ in range(100):  # drain timeout ~10s
                if handle.proc.poll() is not None:
                    break
                await asyncio.sleep(0.1)
            if handle.proc.poll() is None:
                kill = getattr(handle.proc, "kill", None)
                if callable(kill):
                    with contextlib.suppress(ProcessLookupError):
                        kill()
                    with contextlib.suppress(KeyboardInterrupt):
                        handle.proc.wait(timeout=5)
        with contextlib.suppress(Exception):
            await handle.client.aclose()

    async def _cleanup(self, handle: WorkerHandle) -> None:
        """Removes the dead handle — idempotent and identity-aware.

        The sweep may take seconds between `_terminate` (the drain yields the loop) and
        the cleanup: in the meantime an `ensure` may clean the same handle and
        register a NEW worker under the same uds/pid path. Cleanup of an
        old handle NEVER erases the new one's record/paths (flake
        test_worker_idle_eviction, modes 401/402). The lock is only discarded
        when this handle is the current one and no spawn holds it.
        """
        if self._workers.get(handle.user_id) is not handle:
            return  # another spawn is the current one — nothing of this handle is erased
        self._workers.pop(handle.user_id, None)
        self._cgroups.remove(handle.user_id)
        Path(handle.uds_path).unlink(missing_ok=True)
        Path(self._config.ipc_dir / f"{handle.user_id}.pid").unlink(missing_ok=True)
        lock = self._locks.get(handle.user_id)
        if lock is not None and not lock.locked():
            self._locks.pop(handle.user_id, None)

    # --- admin -----------------------------------------------------------------
    async def restart(self, user_id: str, *, force: bool = False) -> str:
        """Stops the user's worker; the next use brings up a new one (fresh env/flags).

        Returns ``"restarted"``, ``"not_running"`` or ``"busy"`` (turn/stream in
        progress and ``force`` false — nothing is stopped).
        """
        handle = self._workers.get(user_id)
        if handle is None:
            return "not_running"
        if not force and (handle.active_streams > 0 or await busy_with_turn(handle)):
            return "busy"
        await self._terminate(handle)
        await self._cleanup(handle)
        return "restarted"

    def status(self) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        now = time.monotonic()
        for user_id, handle in self._workers.items():
            out.append(
                {
                    "user_id": user_id,
                    "pid": handle.proc.pid,
                    "alive": handle.proc.poll() is None,
                    "uds": handle.uds_path,
                    "idle_secs": round(now - handle.last_active, 1),
                    "active_streams": handle.active_streams,
                }
            )
        return out


def secrets_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
