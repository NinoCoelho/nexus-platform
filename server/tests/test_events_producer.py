# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The producer as its own process, the hand-over with the gateway, and token refreshes
shared by the two."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from enterprise_fakes import make_app
from nexus_platform_server.events import __main__ as runner
from nexus_platform_server.events.turns import shared_turn, try_lock
from nexus_platform_server.m365 import M365Error
from test_m365 import _connect, _setup


async def _until(check, seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "condition never met"
        await asyncio.sleep(0.02)


def _free(home: Path, name: str) -> bool:
    with shared_turn(home, name)() as mine:
        return mine


async def _start(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(runner, "WATCH_S", 0.02)
    app = make_app(tmp_path)
    config = app.state.platform.config
    stop = asyncio.Event()
    task = asyncio.create_task(runner.run(config, stop))
    await _until(lambda: not _free(config.data_dir, "google"))
    return app, config, stop, task


async def test_the_producer_takes_the_polling_and_gives_it_back(tmp_path, monkeypatch) -> None:
    _app, config, stop, task = await _start(tmp_path, monkeypatch)
    assert not _free(config.data_dir, "m365")  # the gateway stays out
    stop.set()
    await asyncio.wait_for(task, 5)
    assert _free(config.data_dir, "m365") and _free(config.data_dir, "google")  # and stands in again


@pytest.mark.parametrize("what", ["restore requested", "databases swapped"])
async def test_the_producer_leaves_a_home_being_restored(tmp_path, monkeypatch, what) -> None:
    _app, config, _stop, task = await _start(tmp_path, monkeypatch)
    home = Path(config.data_dir)
    if what == "restore requested":
        (home / ".restore").mkdir()
        (home / ".restore" / "pending.json").write_text("{}")
    else:
        copy = home / "copy.db"
        copy.write_bytes(Path(config.db_path).read_bytes())
        copy.replace(config.db_path)
    await asyncio.wait_for(task, 5)  # nobody asked it to stop
    assert _free(home, "m365")


async def test_the_producer_never_resets_a_running_sync(tmp_path, monkeypatch) -> None:
    app = make_app(tmp_path)
    estore = app.state.platform.enterprise.estore
    assert estore.sync_begin("sharepoint")
    monkeypatch.setattr(runner, "WATCH_S", 0.02)
    stop = asyncio.Event()
    task = asyncio.create_task(runner.run(app.state.platform.config, stop))
    await _until(lambda: not _free(app.state.platform.config.data_dir, "google"))
    assert estore.sync_begin("sharepoint") is False  # still running
    stop.set()
    await asyncio.wait_for(task, 5)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_the_module_runs_listens_and_stops_on_sigterm(tmp_path) -> None:
    make_app(tmp_path)  # creates the home with its databases
    home = tmp_path / "platform"
    port = _free_port()
    env = {**os.environ, "NEXUS_PLATFORM_HOME": str(home), "NEXUS_EVENTS_HTTP": f"127.0.0.1:{port}"}
    proc = subprocess.Popen([sys.executable, "-m", "nexus_platform_server.events"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        deadline = time.monotonic() + 30
        while (fh := try_lock(home, "google")) is not None:
            fh.close()
            assert proc.poll() is None and time.monotonic() < deadline, proc.stdout.read()
            time.sleep(0.1)
        url = f"http://127.0.0.1:{port}/webhook/{'ab' * 16}"
        while True:
            try:
                assert httpx.post(url, json={}, timeout=2).status_code == 404
                break
            except httpx.TransportError:
                assert proc.poll() is None and time.monotonic() < deadline, proc.stdout.read()
                time.sleep(0.1)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=15) == 0, proc.stdout.read()
    finally:
        proc.kill()


async def test_two_processes_refreshing_the_same_token_keep_the_connection(tmp_path) -> None:
    app, idp, master = await _setup(tmp_path)
    from enterprise_fakes import install_transport

    install_transport(app, idp.handle)
    await _connect(app, master)
    ent = app.state.platform.enterprise
    uid = ent.estore._all("SELECT user_id FROM m365_tokens")[0]["user_id"]
    old = ent.estore.m365_get_token(uid)["refresh_token_enc"]
    other = ent.m365._enc("rotated-by-the-other-process")
    used: list[str] = []

    async def token_request(_cfg, form):
        used.append(form["refresh_token"])
        if len(used) == 1:  # meanwhile the other process refreshed and ours is now dead
            ent.estore.m365_rotate_token(uid, old, other)
            raise M365Error("token_rejected", "invalid_grant")
        return {"access_token": "fresh", "expires_in": 3600}

    ent.m365._access.clear()
    ent.m365._token_request = token_request  # type: ignore[method-assign]
    assert await ent.m365._access_token(uid) == "fresh"
    assert used[1] == "rotated-by-the-other-process"

    async def rejected(_cfg, _form):
        raise M365Error("token_rejected", "invalid_grant")

    ent.m365._token_request = rejected  # type: ignore[method-assign]
    ent.estore.m365_drop_dead_token(uid, old)  # a late failure of an old token changes nothing
    assert ent.estore.m365_get_token(uid) is not None
    ent.m365._access.clear()
    with pytest.raises(M365Error):
        await ent.m365._access_token(uid)
    assert ent.estore.m365_get_token(uid) is None
