# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""GET /admin/version + POST /admin/update — gateway self-update.

Coverage: master gate (401/403) on both endpoints, update_available
true/false (current vs latest, offline) and the update lifecycle — flag
`updating` while the command runs, 409 on a duplicate POST, lock released
when the command ends. Hermetic (no git, no network, no subprocess):
`_current_version`/`_latest_version` mocked and Popen faked — same style
as test_devices_push (create_app without lifespan starts nothing).
"""

from __future__ import annotations

import shlex
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from conftest import make_config
from nexus_platform_server import routes_admin
from nexus_platform_server.app import create_app

PW = "pw123456"


def _client(tmp_path: Path) -> tuple[TestClient, Any]:
    app = create_app(make_config(tmp_path / "platform"))
    platform = app.state.platform
    platform.auth.create_user("m@x.com", PW, role="master", plan_id=None)
    platform.auth.create_user("u@x.com", PW, role="user", plan_id=None)
    return TestClient(app), app


def _login(app: Any, email: str) -> dict[str, str]:
    tok = app.state.platform.auth.login(email, PW)["token"]
    return {"Authorization": f"Bearer {tok}"}


def _set_versions(monkeypatch, current: str | None, latest: str | None) -> None:
    monkeypatch.setattr(routes_admin, "_current_version", lambda: current)
    monkeypatch.setattr(routes_admin, "_latest_version", lambda: latest)
    monkeypatch.setattr(routes_admin, "_is_downgrade", lambda _tag: False)
    monkeypatch.setattr(routes_admin, "_short_commit", lambda ref: ref and f"c-{ref}")


class _FakeProc:
    """Popen fake: wait() blocks until release() — the deploy "takes time"."""

    def __init__(self, cmd: list[str]) -> None:
        self.cmd = cmd
        self._done = threading.Event()

    def wait(self, timeout: float | None = None) -> int:
        self._done.wait(5)
        return 0

    def release(self) -> None:
        self._done.set()


def _patch_popen(monkeypatch, procs: list[_FakeProc]) -> None:
    def _popen(cmd: list[str], **_kwargs: Any) -> _FakeProc:
        proc = _FakeProc(cmd)
        procs.append(proc)
        return proc

    # only in routes_admin's namespace — the real subprocess stays intact
    monkeypatch.setattr(
        routes_admin, "subprocess", SimpleNamespace(
            Popen=_popen, STDOUT=subprocess.STDOUT, TimeoutExpired=subprocess.TimeoutExpired
        )
    )


# ── gate ────────────────────────────────────────────────────────────────────


def test_gate_master_on_both_endpoints(tmp_path: Path, monkeypatch) -> None:
    client, app = _client(tmp_path)
    _set_versions(monkeypatch, "sha-1", "sha-2")
    _patch_popen(monkeypatch, [])

    assert client.get("/admin/version").status_code == 401
    assert client.post("/admin/update").status_code == 401
    user = _login(app, "u@x.com")
    r = client.get("/admin/version", headers=user)
    assert r.status_code == 403 and r.json()["code"] == "master_only"
    r = client.post("/admin/update", headers=user)
    assert r.status_code == 403 and r.json()["code"] == "master_only"


# ── GET /admin/version ──────────────────────────────────────────────────────


def test_update_available_true_false(tmp_path: Path, monkeypatch) -> None:
    client, app = _client(tmp_path)
    master = _login(app, "m@x.com")

    _set_versions(monkeypatch, "sha-1", "sha-2")  # behind origin/main
    body = client.get("/admin/version", headers=master).json()
    assert body == {
        "current": "sha-1",
        "latest": "sha-2",
        "current_commit": "c-sha-1",
        "latest_commit": "c-sha-2",
        "update_available": True,
        "updating": False,
    }

    _set_versions(monkeypatch, "sha-2", "sha-2")  # up to date
    assert client.get("/admin/version", headers=master).json()["update_available"] is False

    _set_versions(monkeypatch, "sha-1", None)  # offline / no remote
    body = client.get("/admin/version", headers=master).json()
    assert body["latest"] is None and body["update_available"] is False


# ── POST /admin/update ──────────────────────────────────────────────────────


def test_update_lifecycle_flag_and_duplicate_409(tmp_path: Path, monkeypatch) -> None:
    client, app = _client(tmp_path)
    _set_versions(monkeypatch, "sha-1", "sha-2")
    procs: list[_FakeProc] = []
    _patch_popen(monkeypatch, procs)
    master = _login(app, "m@x.com")

    resp = client.post("/admin/update", headers=master)
    assert resp.status_code == 200
    body = resp.json()
    platform = app.state.platform
    assert body["status"] == "started"
    assert body["command"] == platform.config.update_command
    assert Path(body["log"]).name == "update.log" and Path(body["log"]).exists()

    assert len(procs) == 1  # started once, with the configured command
    assert procs[0].cmd == shlex.split(platform.config.update_command)
    assert getattr(app.state, "update_in_progress", False) is True
    assert client.get("/admin/version", headers=master).json()["updating"] is True

    dup = client.post("/admin/update", headers=master)
    assert dup.status_code == 409
    assert dup.json()["code"] == "update_in_progress"
    assert len(procs) == 1  # nothing new was started

    procs[0].release()  # command ended (failed/rolled back) — lock released
    deadline = time.monotonic() + 5.0
    while getattr(app.state, "update_in_progress", False) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert client.get("/admin/version", headers=master).json()["updating"] is False
    assert client.post("/admin/update", headers=master).status_code == 200  # retry works


def test_update_not_offered_for_a_tag_older_than_the_checkout(tmp_path: Path, monkeypatch) -> None:
    """A host running newer main than the newest tag must not be told to update
    (server-update.sh refuses that downgrade)."""
    client, app = _client(tmp_path)
    _set_versions(monkeypatch, "sha-1", "v0.4.0")
    monkeypatch.setattr(routes_admin, "_is_downgrade", lambda _tag: True)
    r = client.get("/admin/version", headers=_login(app, "m@x.com"))
    assert r.json()["update_available"] is False


def test_latest_version_fetches_tags_with_force(monkeypatch) -> None:
    """A release tag re-created on origin must replace a stale local one."""
    calls: list[tuple[str, ...]] = []

    def _fake_git(_root, *args, **_kw):
        calls.append(args)
        out = "v0.5.1\nv0.5.0\n" if args[0] == "tag" else ""
        return SimpleNamespace(returncode=0, stdout=out)

    monkeypatch.setattr(routes_admin, "_git", _fake_git)
    monkeypatch.setattr(routes_admin, "_remote_cache", (0.0, None))
    assert routes_admin._latest_version() == "v0.5.1"
    fetch = next(a for a in calls if a[0] == "fetch")
    assert "--force" in fetch and "--tags" in fetch


# ── GET /admin/release-notes ────────────────────────────────────────────────


def _release_repo(root: Path) -> None:
    """Same shape as release.yml: the tag sits on a release commit off main."""

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@x", *args],
            cwd=root, check=True, capture_output=True,
        )

    def commit(subject: str) -> None:
        git("commit", "--allow-empty", "-m", subject)

    def release(version: str) -> None:
        git("checkout", "-q", "--detach", "main")
        commit(f"release: {version} (web dist)")
        git("tag", "-a", version, "-m", version)
        git("checkout", "-q", "main")

    git("init", "-q", "-b", "main")
    commit("chore: start")
    release("v0.9.0")
    commit("feat(vault): permalinks")
    release("v0.10.0")
    commit("fix: login label")
    commit("Plain subject")
    release("v0.11.0")


def test_release_notes_pending_and_running(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _release_repo(repo)
    monkeypatch.setattr(routes_admin, "_checkout_root", lambda: repo)
    monkeypatch.setattr(routes_admin, "_latest_version", lambda: "v0.11.0")
    client, app = _client(tmp_path)
    master = _login(app, "m@x.com")

    def notes(current: str) -> list[dict[str, Any]]:
        monkeypatch.setattr(routes_admin, "_current_version", lambda: current)
        return client.get("/admin/release-notes", headers=master).json()["releases"]

    pending = notes("v0.9.0")
    assert [r["version"] for r in pending] == ["v0.11.0", "v0.10.0"]  # numeric order
    assert pending[0]["fixes"] == [{"scope": "", "text": "login label"}]
    assert pending[0]["other"] == [{"scope": "", "text": "Plain subject"}]
    assert pending[0]["features"] == [] and pending[0]["commit"] and pending[0]["date"]
    assert pending[1]["features"] == [{"scope": "vault", "text": "permalinks"}]
    assert pending[1]["other"] == []  # the release commit is not a change

    assert [r["version"] for r in notes("0.9.0")] == ["v0.11.0", "v0.10.0"]  # .deployed-version
    running = notes("v0.11.0")  # up to date: notes of the running release
    assert [r["version"] for r in running] == ["v0.11.0"] and running[0]["fixes"]

    sha = subprocess.run(
        ["git", "rev-parse", "v0.10.0^"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()  # untagged checkout: only what it does not contain yet
    subprocess.run(["git", "checkout", "-q", sha], cwd=repo, check=True, capture_output=True)
    assert [r["version"] for r in notes(sha)] == ["v0.11.0"]


def test_release_notes_master_only(tmp_path: Path) -> None:
    client, app = _client(tmp_path)
    assert client.get("/admin/release-notes").status_code == 401
    r = client.get("/admin/release-notes", headers=_login(app, "u@x.com"))
    assert r.status_code == 403 and r.json()["code"] == "master_only"
