# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Keep-alive of workers whose owner has a published dashboard.

The owner's worker rebuilds the TV snapshots; dropping it for inactivity
freezes the data. Fake proc/handle, real DB (no subprocess).
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

import nexus_platform_server.supervisor as sup_mod
from nexus_platform_server.config import PlatformConfig
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.supervisor import WorkerHandle, WorkerSupervisor


class _FakeProc:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._rc: int | None = None

    def poll(self) -> int | None:
        return self._rc


def _config(tmp_path: Path, *, keep: bool = True, cap: int = 16) -> PlatformConfig:
    return PlatformConfig(
        data_dir=tmp_path,
        gateway_base_url="http://127.0.0.1:18999",
        jwt_ttl_minutes=30,
        worker_idle_secs=0,  # everything idle on the first sweep
        worker_cap=cap,
        spawn_timeout_secs=10,
        sweep_secs=30,
        seed_skills=None,
        bridge_tools=[],
        default_model=None,
        models={},
        keep_alive_published_dashboards=keep,
    )


def _make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **kw):
    store = PlatformStore(tmp_path / "gateway.sqlite")
    sup = WorkerSupervisor(_config(tmp_path, **kw), store, satellite_status=None)
    ipc = tmp_path / "ipc"
    ipc.mkdir(parents=True, exist_ok=True)

    async def fake_terminate(handle: WorkerHandle) -> None:
        handle.proc._rc = -15

    async def fake_busy(handle: WorkerHandle) -> bool:
        return False

    sup._terminate = fake_terminate  # type: ignore[method-assign]
    monkeypatch.setattr(sup_mod, "busy_with_turn", fake_busy)
    return sup, store, ipc


def _add(sup: WorkerSupervisor, uid: str, pid: int, ipc: Path, last: float = 0.0) -> None:
    sup._workers[uid] = WorkerHandle(
        user_id=uid,
        proc=_FakeProc(pid),  # type: ignore[arg-type]
        token=f"tok-{uid}",
        uds_path=str(ipc / f"{uid}.sock"),
        log_path=str(ipc / f"{uid}.log"),
        client=object(),  # type: ignore[arg-type]
        started_at=0.0,
        last_active=last,
    )


def _publish(store: PlatformStore, slug: str, owner: str) -> None:
    store.upsert_published_dashboard(
        slug, owner, title="t", access="link", group_ids=[], user_ids=[],
        snapshot={}, branding=None, updated_at="2026-01-01T00:00:00Z",
    )


async def test_owner_with_published_dashboard_is_spared(tmp_path, monkeypatch):
    sup, store, ipc = _make(tmp_path, monkeypatch)
    _publish(store, "tv", "owner")
    _add(sup, "owner", 1, ipc)
    _add(sup, "plain", 2, ipc)
    await sup._sweep_once()
    assert "owner" in sup._workers
    assert "plain" not in sup._workers


async def test_option_off_restores_old_behavior(tmp_path, monkeypatch):
    sup, store, ipc = _make(tmp_path, monkeypatch, keep=False)
    _publish(store, "tv", "owner")
    _add(sup, "owner", 1, ipc)
    await sup._sweep_once()
    assert "owner" not in sup._workers


async def test_unpublish_returns_worker_to_normal_rule(tmp_path, monkeypatch):
    sup, store, ipc = _make(tmp_path, monkeypatch)
    _publish(store, "tv", "owner")
    _add(sup, "owner", 1, ipc)
    await sup._sweep_once()
    assert "owner" in sup._workers
    assert store.unpublish_dashboard("tv", "owner") is True
    await sup._sweep_once()
    assert "owner" not in sup._workers


async def test_cap_still_applies_and_logs(tmp_path, monkeypatch, caplog):
    sup, store, ipc = _make(tmp_path, monkeypatch, cap=1)
    sup._config.worker_idle_secs = 10**9  # nothing idle: only the cap acts
    _publish(store, "tv", "owner")
    _add(sup, "owner", 1, ipc, last=1.0)  # oldest → LRU
    _add(sup, "other", 2, ipc, last=2.0)
    with caplog.at_level(logging.WARNING, logger=sup_mod.log.name):
        await sup._sweep_once()
    assert "owner" not in sup._workers
    assert "other" in sup._workers
    assert any(r.levelno == logging.WARNING and "owner" in r.message for r in caplog.records)
