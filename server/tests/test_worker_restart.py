# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Worker restart by the admin: terminates and clears the handle; respects an active turn."""

from __future__ import annotations

from pathlib import Path

import pytest

import nexus_platform_server.supervisor as sup_mod
from nexus_platform_server.supervisor import WorkerSupervisor
from test_supervisor_race import _FakeStore, _config, _handle, _write_spawn_files


@pytest.fixture
def sup(tmp_path: Path, monkeypatch):
    s = WorkerSupervisor(_config(tmp_path), _FakeStore(), satellite_status=None)
    ipc = tmp_path / "ipc"
    ipc.mkdir(parents=True)
    h = _handle("u1", 111, ipc, "tok")
    s._workers["u1"] = h
    _write_spawn_files(h, ipc)
    s._ipc = ipc
    killed: list[int] = []

    async def fake_terminate(handle):
        handle.proc._rc = -15
        killed.append(handle.proc.pid)

    monkeypatch.setattr(s, "_terminate", fake_terminate)
    s.killed = killed
    return s


async def _busy(_h):
    return True


async def _idle(_h):
    return False


async def test_restart_terminates_and_cleans(sup, monkeypatch):
    monkeypatch.setattr(sup_mod, "busy_with_turn", _idle)
    assert await sup.restart("u1") == "restarted"
    assert sup.killed == [111] and "u1" not in sup._workers
    assert not (sup._ipc / "u1.pid").exists()


async def test_restart_refuses_busy_unless_forced(sup, monkeypatch):
    monkeypatch.setattr(sup_mod, "busy_with_turn", _busy)
    assert await sup.restart("u1") == "busy"
    assert sup.killed == [] and "u1" in sup._workers
    assert await sup.restart("u1", force=True) == "restarted"
    assert sup.killed == [111]


async def test_restart_not_running(sup):
    assert await sup.restart("nobody") == "not_running"
