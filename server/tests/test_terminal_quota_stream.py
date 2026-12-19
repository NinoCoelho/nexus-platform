# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Terminal on the server: /workspace disk quota, clear workspace and
partial output streaming (NDJSON with tool_progress)."""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from nexus_platform_server.terminal_sandbox import (
    TerminalPolicy,
    TerminalSandbox,
    dir_size_bytes,
    terminal_policy,
)

from test_terminal_sandbox import FakeDocker, FakeSandbox, _dispatch, _serve, _user


async def _stop(server):
    server.should_exit = True
    await asyncio.sleep(0.1)


def _home(app, uid) -> Path:
    return Path(app.state.platform.store.get_user(uid)["home_path"])


def _fill(ws: Path, mb: float) -> None:
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "big.bin").write_bytes(b"\0" * int(mb * 1024 * 1024))


# --- policy / measurement --------------------------------------------------------
def test_policy_disk_default_and_clamp():
    on = {"can_server_terminal": True}
    assert terminal_policy({"flags_json": json.dumps(on)}).disk_mb == 1024
    assert terminal_policy({"flags_json": json.dumps({**on, "terminal_disk_mb": 50})}).disk_mb == 50
    assert terminal_policy({"flags_json": json.dumps({**on, "terminal_disk_mb": -5})}).disk_mb == 0
    assert terminal_policy({"flags_json": json.dumps({**on, "terminal_disk_mb": "x"})}).disk_mb == 1024


def test_dir_size_counts_files_ignores_symlinks_and_stops_early(tmp_path: Path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "f").write_bytes(b"x" * 10_000)
    (tmp_path / "link").symlink_to(tmp_path / "a")
    assert dir_size_bytes(tmp_path) >= 10_000
    assert dir_size_bytes(tmp_path) < 200_000  # symlink does not duplicate
    assert dir_size_bytes(tmp_path / "nao-existe") == 0
    assert dir_size_bytes(tmp_path, stop_after=1) >= 10_000


# --- quota on the gateway -------------------------------------------------------------
async def test_quota_blocks_before_running_and_reports_usage(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True, "terminal_disk_mb": 1})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        ws = _home(app, uid) / "terminal-workspace"
        body = {"tool": "terminal", "args": {"command": "ls"}, "confirmed": True}

        r = await _dispatch(port, body)  # empty workspace: runs and reports
        assert r.status_code == 200
        rep = r.json()["result"]["workspace"]
        assert rep["quota_mb"] == 1 and rep["over_quota"] is False and len(fake.execs) == 1

        _fill(ws, 2)  # exceeds the 1 MB quota
        r = await _dispatch(port, body)
        assert r.status_code == 413
        err = r.json()["error"]
        assert err["code"] == "workspace_quota_exceeded" and err["quota_mb"] == 1
        assert "Clear workspace" in err["message"]
        assert len(fake.execs) == 1  # NÃO executou
    finally:
        await _stop(server)


async def test_command_that_overflows_is_flagged_in_its_result(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True, "terminal_disk_mb": 1})
        fake = FakeSandbox()
        ws = _home(app, uid) / "terminal-workspace"
        orig = fake.exec

        async def exec_and_write(**kw):
            _fill(ws, 2)
            return await orig(**kw)

        fake.exec = exec_and_write  # type: ignore[method-assign]
        app.state.platform.terminal_sandbox = fake
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "dd"}, "confirmed": True})
        rep = r.json()["result"]["workspace"]
        assert r.status_code == 200 and rep["over_quota"] is True and "quota" in rep["note"]
    finally:
        await _stop(server)


async def test_quota_zero_means_unlimited(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True, "terminal_disk_mb": 0})
        app.state.platform.terminal_sandbox = FakeSandbox()
        _fill(_home(app, uid) / "terminal-workspace", 2)
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "ls"}, "confirmed": True})
        assert r.status_code == 200 and r.json()["result"]["workspace"]["over_quota"] is False
    finally:
        await _stop(server)


# --- clear workspace (user) --------------------------------------------------------
async def test_user_clears_only_own_workspace(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True, "terminal_disk_mb": 5})
        other = app.state.platform.auth.create_user("o@x.com", "pw123456", role="user", plan_id=None)
        mine = _home(app, uid) / "terminal-workspace"
        theirs = Path(other["home_path"]) / "terminal-workspace"
        (mine / "sub").mkdir(parents=True)
        (mine / "sub" / "f").write_text("x")
        (mine / "g").write_text("y")
        theirs.mkdir(parents=True)
        (theirs / "keep").write_text("z")
        vault_file = _home(app, uid) / "keep-me.txt"
        vault_file.write_text("v")
        fake = FakeSandbox()
        removed: list[str] = []

        async def _remove(user_id):
            removed.append(user_id)

        fake.remove = _remove  # type: ignore[attr-defined]
        app.state.platform.terminal_sandbox = fake
        token = await _login_token_for(app)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as c:
            h = {"Authorization": f"Bearer {token}"}
            assert (await c.post("/api/terminal/workspace/clear")).status_code == 401
            u = (await c.get("/api/terminal/workspace", headers=h)).json()
            assert u["enabled"] and u["quota_mb"] == 5 and u["used_mb"] >= 0
            r = await c.post("/api/terminal/workspace/clear", headers=h)
            assert r.status_code == 200 and r.json()["removed_entries"] == 2
        assert list(mine.iterdir()) == [] and mine.is_dir()
        assert (theirs / "keep").exists() and vault_file.exists()
        assert removed == [uid]  # container/jobs terminated before deleting
    finally:
        await _stop(server)


async def _login_token_for(app) -> str:
    return app.state.platform.auth.login("t@x.com", "pw123456")["token"]


# --- streaming parcial ---------------------------------------------------------------
async def test_stream_true_returns_ndjson_progress_then_result(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, {"can_server_terminal": True})
        app.state.platform.terminal_sandbox = FakeSandbox()
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as c:
            r = await c.post(
                "/internal/bridge/dispatch",
                json={"tool": "terminal", "args": {"command": "echo hello"},
                      "confirmed": True, "stream": True},
                headers={"Authorization": "Bearer inst-tok"},
            )
        assert r.status_code == 200 and "ndjson" in r.headers["content-type"]
        frames = [json.loads(line) for line in r.text.splitlines() if line.strip()]
        prog = [f for f in frames if f["type"] == "tool_progress"]
        assert [f["seq"] for f in prog] == [1, 2] and all(f["stream"] == "stdout" for f in prog)
        assert b"".join(base64.b64decode(f["chunk_b64"]) for f in prog) == b"hello\n"
        final = frames[-1]
        assert final["type"] == "tool_result" and final["status"] == 200
        assert final["body"]["ok"] and final["body"]["result"]["stdout"] == "hello\n"
    finally:
        await _stop(server)


async def test_stream_still_returns_plain_json_for_confirmation_and_quota(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True, "terminal_disk_mb": 1})
        app.state.platform.terminal_sandbox = FakeSandbox()
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "ls"}, "stream": True})
        assert r.status_code == 409 and r.json()["error"]["code"] == "confirmation_required"
        _fill(_home(app, uid) / "terminal-workspace", 2)
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "ls"},
                                   "confirmed": True, "stream": True})
        assert r.status_code == 413 and r.headers["content-type"].startswith("application/json")
    finally:
        await _stop(server)


async def test_sandbox_delivers_chunks_with_injected_docker(tmp_path: Path):
    sb = TerminalSandbox(docker=FakeDocker(exec_result=(0, b"A" * 300_000, b"err")))
    got: list[tuple[str, int]] = []
    res = await sb.exec(
        user_id="u1", op_id="op", command="x", cwd=None, timeout_s=5, workspace=tmp_path,
        policy=TerminalPolicy(), on_chunk=lambda n, d: got.append((n, len(d))),
    )
    assert res.ok and got == [("stdout", 262144), ("stdout", 37856), ("stderr", 3)]


async def test_worker_proxy_forwards_progress_and_returns_final(monkeypatch, tmp_path: Path):
    """Worker requests a stream only with the sink on, relays the chunks and returns the result."""
    from platform_core.agent import tool_progress
    from nexus_platform_worker.bridge import make_bridge_proxy

    app, server, port = await _serve(tmp_path)
    got: list[tuple[str, dict]] = []
    tool_progress.set_sink(lambda sid, data: got.append((sid, data)))
    monkeypatch.setattr("nexus_platform_worker.bridge._session_id", lambda: "sess-1")
    try:
        _user(app, {"can_server_terminal": True})
        app.state.platform.terminal_sandbox = FakeSandbox()
        proxy = make_bridge_proxy(f"http://127.0.0.1:{port}", "inst-tok", "terminal",
                                  approve=_approve_server)
        out = json.loads(await proxy({"command": "echo hello"}))
        assert out["ok"] and out["result"]["stdout"] == "hello\n"
        assert [d["text"] for _, d in got] == ["hel", "lo\n"] and got[0][0] == "sess-1"
    finally:
        tool_progress.set_sink(None)
        await _stop(server)


async def _approve_server(_payload):
    return None  # run on the server


# --- REAL Docker (skipped without Docker/image) ---------------------------------------------
def _docker_ready() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(
            ["docker", "image", "inspect", "nexus-terminal:latest"], capture_output=True, timeout=15
        ).returncode == 0
    except Exception:
        return False


@pytest.mark.integration
@pytest.mark.skipif(not _docker_ready(), reason="docker or nexus-terminal image missing")
async def test_real_docker_streams_output_while_command_runs(tmp_path: Path):
    sb = TerminalSandbox(image="nexus-terminal:latest")
    stamps: list[tuple[float, str]] = []
    loop = asyncio.get_running_loop()
    try:
        res = await sb.exec(
            user_id="inttest-stream", op_id="st1",
            command="echo first; sleep 2; echo second", cwd=None, timeout_s=30,
            workspace=tmp_path / "ws", policy=TerminalPolicy(),
            on_chunk=lambda n, d: stamps.append((loop.time(), d.decode())),
        )
        assert res.ok and res.stdout == "first\nsecond\n"
        first = next(t for t, text in stamps if "first" in text)
        second = next(t for t, text in stamps if "second" in text)
        assert second - first >= 1.5  # "first" arrived BEFORE the end of the command
    finally:
        await sb.remove("inttest-stream")
