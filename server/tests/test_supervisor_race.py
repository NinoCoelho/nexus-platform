# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Sweep-terminate × ensure-spawn race — root cause of the flake
``test_worker_idle_eviction_respects_open_streams`` (modes 401/402).

``_sweep_once`` evicts with ``await self._terminate(handle)`` (the drain yields the
loop for up to ~10s) and ONLY AFTER that ``await self._cleanup(handle)``. In the middle of that
await, an ``ensure(user_id)`` sees the dead handle, does cleanup OUTSIDE the
single-flight and spawns a NEW worker (same uds/pid path). When the sweep
resumes, the OLD handle's cleanup erases the NEW one's registration, lock and
paths — a live worker outside the registry: ``get_by_token`` fails
("invalid instance token", mode 401), listing does not show it, pid file missing.

Deterministic: fake proc/handle control the order; the fake ``_terminate``
marks the death and SUSPENDS in the middle of the drain until the test runs ``ensure``.
Sem sleeps.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from nexus_platform_server.config import PlatformConfig
from nexus_platform_server.supervisor import WorkerHandle, WorkerSupervisor


class _FakeProc:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._rc: int | None = None

    def poll(self) -> int | None:
        return self._rc


class _FakeStore:
    def get_user(self, user_id: str):
        return {"id": user_id, "home_path": "/tmp/nx-home"}

    def get_plan(self, plan_id: str):
        return None

    def disabled_skills(self, user_id: str) -> list[str]:
        return []

    def resolve_credentials_for_user(self, user):
        return []


def _config(tmp_path: Path) -> PlatformConfig:
    return PlatformConfig(
        data_dir=tmp_path,
        gateway_base_url="http://127.0.0.1:18999",
        jwt_ttl_minutes=30,
        worker_idle_secs=0,  # evicts on the first sweep (deterministic)
        worker_cap=16,
        spawn_timeout_secs=10,
        sweep_secs=30,
        seed_skills=None,
        bridge_tools=[],
        default_model=None,
        models={},
    )


def _handle(uid: str, pid: int, ipc_dir: Path, token: str) -> WorkerHandle:
    return WorkerHandle(
        user_id=uid,
        proc=_FakeProc(pid),
        token=token,
        uds_path=str(ipc_dir / f"{uid}.sock"),
        log_path=str(ipc_dir / f"{uid}.log"),
        client=object(),  # type: ignore[arg-type] — never used on these paths
        started_at=0.0,
    )


def _write_spawn_files(handle: WorkerHandle, ipc_dir: Path) -> None:
    """The effects of _spawn that the race threatens: pid file + socket on disk."""
    (ipc_dir / f"{handle.user_id}.pid").write_text(str(handle.proc.pid), encoding="utf-8")
    (ipc_dir / f"{handle.user_id}.sock").write_bytes(b"")


async def _race_fixture(sup: WorkerSupervisor, ipc_dir: Path):
    """Sweep evicts the old worker; DURING the terminate await, ensure()
    spawns the new one; the sweep then runs the old handle's cleanup."""
    old = _handle("u1", 111, ipc_dir, "tok-old")
    sup._workers["u1"] = old
    _write_spawn_files(old, ipc_dir)

    died = asyncio.Event()
    go = asyncio.Event()

    async def fake_terminate(handle: WorkerHandle) -> None:
        handle.proc._rc = -15  # morre durante o drain (SIGTERM)
        died.set()  # signals the MIDDLE of terminate
        await go.wait()  # stays suspended — the await that opens the race

    sup._terminate = fake_terminate  # type: ignore[method-assign]

    async def fake_busy(handle: WorkerHandle) -> bool:
        return False  # no active turn → evicts

    import nexus_platform_server.supervisor as sup_mod

    sup_mod.busy_with_turn = fake_busy

    # The spawn is faked (the race is in the terminate/cleanup × ensure pair) —
    # registration of the new one + pid/uds on disk, exactly the effects the
    # old one's cleanup must not destroy. NEVER a real subprocess here.
    async def fake_spawn(uid: str) -> WorkerHandle:
        handle = _handle(uid, 222, ipc_dir, "tok-new")
        sup._workers[uid] = handle
        _write_spawn_files(handle, ipc_dir)
        return handle

    sup._spawn = fake_spawn  # type: ignore[method-assign]

    return old, died, go


@pytest.mark.timeout(30)
async def test_sweep_cleanup_never_kills_the_fresh_spawn(tmp_path: Path) -> None:
    sup = WorkerSupervisor(_config(tmp_path), _FakeStore(), satellite_status=None)
    ipc_dir = tmp_path / "ipc"
    ipc_dir.mkdir(parents=True)
    old, died, go = await _race_fixture(sup, ipc_dir)

    sweep = asyncio.create_task(sup._sweep_once())
    await died.wait()  # terminate in flight: old worker dead, cleanup pending

    # The request arrives NOW (inside the sweep's terminate await):
    handle2 = await sup.ensure("u1")
    assert handle2 is not old
    assert sup._workers.get("u1") is handle2

    go.set()  # the sweep resumes and runs the OLD handle's cleanup
    await asyncio.wait_for(sweep, 5)

    # The old one's cleanup must NOT erase the new worker (identity):
    assert sup._workers.get("u1") is handle2, (
        "old handle cleanup removed the new worker's registration"
    )
    assert sup.get_by_token(handle2.token) is handle2, (
        "get_by_token cannot find the new worker (the flake's 401 mode)"
    )
    assert (ipc_dir / "u1.pid").read_text(encoding="utf-8").strip() == str(
        handle2.proc.pid
    ), "new worker's pid file was erased by the old one's cleanup"
    assert (ipc_dir / "u1.sock").exists(), "new worker's uds was erased"


@pytest.mark.timeout(30)
async def test_stale_cleanup_is_a_noop_after_new_spawn(tmp_path: Path) -> None:
    """Duplicate/old-handle cleanup is a no-op — even when called twice."""
    sup = WorkerSupervisor(_config(tmp_path), _FakeStore(), satellite_status=None)
    ipc_dir = tmp_path / "ipc"
    ipc_dir.mkdir(parents=True)

    old = _handle("u1", 111, ipc_dir, "tok-old")
    sup._workers["u1"] = old
    _write_spawn_files(old, ipc_dir)

    new = _handle("u1", 222, ipc_dir, "tok-new")
    sup._workers["u1"] = new  # spawn mais novo registrado
    _write_spawn_files(new, ipc_dir)

    await sup._cleanup(old)  # old one's cleanup — must not touch the new one
    await sup._cleanup(old)  # duplicado — no-op

    assert sup._workers.get("u1") is new
    assert sup.get_by_token("tok-new") is new
    assert (ipc_dir / "u1.pid").read_text(encoding="utf-8").strip() == "222"
    assert (ipc_dir / "u1.sock").exists()


@pytest.mark.timeout(30)
async def test_cleanup_of_current_handle_still_cleans(tmp_path: Path) -> None:
    """The original contract still holds: cleanup of the CURRENT handle removes registration,
    paths and the lock (when not held)."""
    sup = WorkerSupervisor(_config(tmp_path), _FakeStore(), satellite_status=None)
    ipc_dir = tmp_path / "ipc"
    ipc_dir.mkdir(parents=True)

    h = _handle("u1", 111, ipc_dir, "tok")
    sup._workers["u1"] = h
    sup._locks.setdefault("u1", asyncio.Lock())
    _write_spawn_files(h, ipc_dir)

    await sup._cleanup(h)
    await sup._cleanup(h)  # idempotente

    assert "u1" not in sup._workers
    assert not (ipc_dir / "u1.pid").exists()
    assert not (ipc_dir / "u1.sock").exists()


@pytest.mark.timeout(30)
async def test_ensure_waits_for_a_spawning_worker(tmp_path: Path) -> None:
    """Login fires several requests at once: the first does the spawn, the
    others MUST NOT receive the not-yet-ready handle (nonexistent socket →
    503 "worker unreachable" on screen, which then goes away on its own)."""
    sup = WorkerSupervisor(_config(tmp_path), _FakeStore(), satellite_status=None)
    ipc_dir = tmp_path / "ipc"
    ipc_dir.mkdir(parents=True)
    registered = asyncio.Event()
    release = asyncio.Event()
    spawns: list[WorkerHandle] = []

    async def slow_spawn(uid: str) -> WorkerHandle:
        handle = _handle(uid, 333, ipc_dir, "tok")
        sup._workers[uid] = handle  # registered before /health, like the real one
        registered.set()
        await release.wait()  # "wait_ready"
        handle.ready = True
        spawns.append(handle)
        return handle

    sup._spawn = slow_spawn  # type: ignore[method-assign]

    first = asyncio.create_task(sup.ensure("u1"))
    await registered.wait()
    second = asyncio.create_task(sup.ensure("u1"))
    await asyncio.sleep(0.05)
    assert not second.done(), "ensure returned a worker that is not ready yet"

    release.set()
    h1, h2 = await asyncio.wait_for(asyncio.gather(first, second), 5)
    assert h1 is h2 and h2.ready
    assert len(spawns) == 1
