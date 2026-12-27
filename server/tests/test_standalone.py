"""Standalone edition (single-user Mac app): account, launch secret, guard and process."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict, deque
from pathlib import Path

import httpx
import pytest

from conftest import make_config
from nexus_platform_server import routes_extension as ext
from nexus_platform_server.app import create_app
from nexus_platform_server.backup import boot
from nexus_platform_server.capabilities import feature_snapshot
from nexus_platform_server.config import PlatformConfig
from nexus_platform_server.standalone import NotSingleUser, blocked, harden

SECRET = "s" * 43


def _app(tmp_path: Path, secret: str | None = SECRET):
    app = create_app(harden(make_config(tmp_path / "platform")))
    app.state.platform.local_secret = secret
    return app


def _client(app, base: str = "http://127.0.0.1:18930"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base)


async def _session(client, secret: str = SECRET) -> httpx.Response:
    return await client.post("/auth/local/session", headers={"X-Nexus-Local-Secret": secret})


async def test_first_start_creates_the_only_user_and_opens_a_session(tmp_path):
    app = _app(tmp_path)
    async with _client(app) as c:
        token = (await _session(c)).json()["token"]
        me = (await c.get("/auth/me", headers={"Authorization": f"Bearer {token}"})).json()
        status = (await c.get("/auth/status")).json()
    assert (me["role"], me["edition"]) == ("master", "standalone")
    assert status == {"users": 1, "bootstrap_open": False, "edition": "standalone"}
    store = app.state.platform.store
    features = feature_snapshot(store.get_plan(store.list_users()[0]["plan_id"]))
    assert features["can_workflows"] and features["can_dashboards"]
    assert not features["can_m365"] and not features["can_google"] and not features["can_yolo_session"]


async def test_a_new_launch_revokes_the_previous_session(tmp_path):
    async with _client(_app(tmp_path)) as c:
        first = (await _session(c)).json()["token"]
        second = (await _session(c)).json()["token"]
        codes = [
            (await c.get("/auth/me", headers={"Authorization": f"Bearer {t}"})).status_code
            for t in (first, second)
        ]
    assert codes == [401, 200]


@pytest.mark.parametrize("expected,given", [(SECRET, "wrong"), (SECRET, ""), (None, "")])
async def test_wrong_secret_is_refused(tmp_path, expected, given):
    async with _client(_app(tmp_path, expected)) as c:
        assert (await _session(c, given)).status_code == 403


async def test_pair_code_pairs_a_satellite_once(tmp_path, monkeypatch):
    monkeypatch.setattr(ext, "_attempts", defaultdict(deque))  # the limiter is shared by the whole process
    monkeypatch.setattr(ext, "_global_attempts", deque())
    async with _client(_app(tmp_path)) as c:
        head = {"X-Nexus-Local-Secret": SECRET}
        code = (await c.post("/auth/local/pair-code", headers=head)).json()["code"]
        body = {"code": code, "name": "Mac", "refresh": True}
        first = await c.post("/satellite/pair", json=body)
        again = await c.post("/satellite/pair", json=body)
    assert first.status_code == 200 and first.json()["device_token"]
    assert again.status_code >= 400


async def test_server_edition_has_no_local_routes(tmp_path):
    app = create_app(make_config(tmp_path / "platform"))
    async with _client(app) as c:
        assert (await _session(c)).status_code in (404, 405)
        assert (await c.get("/auth/status")).json()["edition"] == "server"
    assert app.state.platform.store.count_users() == 0


@pytest.mark.parametrize(
    "method,path,expected",
    [
        ("POST", "/auth/bootstrap", True),
        ("POST", "/auth/login", True),
        ("GET", "/auth/oidc/login", True),
        ("POST", "/admin/invites", True),
        ("PATCH", "/admin/groups/x", True),
        ("GET", "/admin/groups", False),
        ("POST", "/admin/update", True),
        ("GET", "/google/connect", True),
        ("GET", "/admin/google", True),
        ("GET", "/api/handover/x", True),
        ("GET", "/external", False),
        ("POST", "/auth/local/session", False),
        ("POST", "/admin/providers", False),
        ("PUT", "/admin/backup/schedule", False),
        ("POST", "/satellite/pair", False),
    ],
)
def test_blocked(method, path, expected):
    assert blocked(method, path) is expected


async def test_guard_refuses_foreign_hosts(tmp_path):
    app = _app(tmp_path)
    async with _client(app, "http://evil.example:18930") as c:
        assert (await _session(c)).status_code == 403
    async with _client(app) as c:
        assert (await c.post("/admin/update")).json()["code"] == "not_in_standalone"


def test_refuses_a_multi_user_home(tmp_path):
    config = make_config(tmp_path / "platform")
    auth = create_app(config).state.platform.auth
    for mail in ("a@x.com", "b@x.com"):
        auth.create_user(mail, "pw123456", role="user", plan_id=None)
    with pytest.raises(NotSingleUser):
        create_app(harden(config))


def test_policy_wins_over_platform_toml(tmp_path, monkeypatch):
    (tmp_path / "platform.toml").write_text(
        '[server]\npublic_url = "https://x"\n[terminal]\nenabled = true\n[workers]\nidle_secs = 5\n'
    )
    monkeypatch.setenv("NEXUS_PLATFORM_HOME", str(tmp_path))
    assert PlatformConfig.load().edition == "server"
    monkeypatch.setenv("NEXUS_PLATFORM_EDITION", "standalone")
    config = PlatformConfig.load()
    assert config.standalone and not config.terminal_enabled and config.public_url is None
    assert config.worker_idle_secs > 86400 and "terminal" in config.bridge_tools
    assert {"filesystem", "net_check", "sys_check", "desktop_observe", "desktop_act"} <= set(config.bridge_tools)
    assert dataclasses.replace(config, edition="server").standalone is False


def test_restore_request_exits_for_the_app_to_relaunch(tmp_path):
    code = "from nexus_platform_server.backup import boot; boot.reexec()"
    env = {**os.environ, "NEXUS_PLATFORM_EDITION": "standalone"}
    assert subprocess.run([sys.executable, "-c", code], env=env).returncode == boot.RESTART_EXIT_CODE


# --- the real process ---------------------------------------------------------


def _start(home: Path, port: int = 0) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "nexus_platform_server.standalone", "--port", str(port)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={**os.environ, "NEXUS_PLATFORM_HOME": str(home)},
    )


def _hello(proc: subprocess.Popen, line: str = SECRET) -> dict:
    proc.stdin.write(line.encode() + b"\n")
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())


def test_process_serves_and_stops_with_the_app(tmp_path):
    proc = _start(tmp_path)
    try:
        ready = _hello(proc)
        assert ready["ready"] is True
        base = f"http://127.0.0.1:{ready['port']}"
        req = urllib.request.Request(
            base + "/auth/local/session", method="POST", headers={"X-Nexus-Local-Secret": SECRET}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            assert json.load(resp)["token"]
        # a second gateway on the same port reports it instead of dying silently
        other = _start(tmp_path / "other", ready["port"])
        assert _hello(other)["error"] == "port_in_use"
        assert other.wait(10) == 3
        deadline = time.monotonic() + 30  # the worker is started without any request
        while not (pids := [int(p.read_text() or 0) for p in (tmp_path / "ipc").glob("*.pid")]):
            assert time.monotonic() < deadline
            time.sleep(0.1)
        proc.stdin.close()  # the app died
        assert proc.wait(30) == 0
        for pid in pids:
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
        with pytest.raises(urllib.error.URLError):
            urllib.request.urlopen(base + "/healthz", timeout=2)
    finally:
        proc.kill()


def test_process_refuses_to_run_without_a_secret(tmp_path):
    proc = _start(tmp_path)
    assert _hello(proc, "")["error"] == "no_secret"
    assert proc.wait(10) == 2
