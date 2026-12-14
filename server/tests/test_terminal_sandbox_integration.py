"""Isolamento do sandbox com Docker REAL — pulado sem Docker ou sem a imagem.

Build da imagem:  docker build -t nexus-terminal:latest server/terminal-image
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.terminal_sandbox import TerminalPolicy, TerminalSandbox

IMAGE = "nexus-terminal:latest"


def _docker_ready() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(
            ["docker", "image", "inspect", IMAGE], capture_output=True, timeout=15
        ).returncode == 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _docker_ready(), reason="docker ou imagem nexus-terminal ausente")


async def _run(sb, tmp_path, command, op, timeout_s=20, **policy):
    return await sb.exec(
        user_id="inttest", op_id=op, command=command, cwd=None, timeout_s=timeout_s,
        workspace=tmp_path / "ws", policy=TerminalPolicy(**policy),
    )


async def test_isolation_with_real_docker(tmp_path: Path):
    sb = TerminalSandbox(image=IMAGE)
    try:
        r = await _run(sb, tmp_path, "echo oi > /workspace/a.txt; id -u; pwd", "i1")
        uid, cwd = r.stdout.split()
        assert r.ok and uid != "0" and cwd == "/workspace"
        assert (tmp_path / "ws" / "a.txt").read_text().strip() == "oi"  # workspace aparece no host

        r = await _run(sb, tmp_path, "touch /etc/pwned 2>&1; echo rc=$?", "i2")
        assert "Read-only file system" in r.stdout and "rc=1" in r.stdout
        assert (await _run(sb, tmp_path, "touch /tmp/ok && echo ok", "i3")).stdout.strip() == "ok"

        # não enxerga o host: sem /Users, sem home de outro usuário, sem socket do Docker
        r = await _run(sb, tmp_path, "ls /Users /var/run/docker.sock /run/docker.sock 2>&1", "i4")
        assert r.stdout.count("No such file or directory") == 3

        # rede desligada por padrão
        r = await _run(sb, tmp_path, "curl -m 4 -sS https://example.com 2>&1", "i5")
        assert "Could not resolve host" in r.stdout

        # nenhuma capability efetiva; limites do plano aplicados no cgroup
        r = await _run(sb, tmp_path, "grep CapEff /proc/self/status; cat /sys/fs/cgroup/memory.max /sys/fs/cgroup/pids.max", "i6")
        lines = r.stdout.split()
        assert lines[1] == "0000000000000000" and lines[2] == str(512 * 1024 * 1024) and lines[3] == "256"
    finally:
        await sb.remove("inttest")


async def test_timeout_kills_the_whole_tree_and_cancel_works(tmp_path: Path):
    sb = TerminalSandbox(image=IMAGE)
    try:
        slow = await sb.exec(user_id="inttest", op_id="t1", command="(sleep 123 &); sleep 123",
                             cwd=None, timeout_s=2, workspace=tmp_path / "ws",
                             policy=TerminalPolicy(timeout_s=2))
        assert slow.timed_out and not slow.ok
        left = await _run(sb, tmp_path, "pgrep -f '[s]leep 123' | wc -l", "t2")
        assert left.stdout.strip() == "0"  # `[s]` evita casar com a própria linha do pgrep

        task = asyncio.create_task(_run(sb, tmp_path, "sleep 77; echo nao-imprime", "t3", timeout_s=60))
        await asyncio.sleep(1.5)
        await sb.cancel("t3")
        res = await task
        assert res.cancelled and "nao-imprime" not in res.stdout
    finally:
        await sb.remove("inttest")


async def test_end_to_end_through_the_gateway_with_real_docker(tmp_path: Path):
    cfg = make_config(tmp_path / "platform", sweep_secs=9999, bridge_tools=["terminal"])
    cfg.terminal_enabled, cfg.terminal_image = True, IMAGE
    app = create_app(cfg)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.05)
    port = int(server.servers[0].sockets[0].getsockname()[1])
    try:
        store = app.state.platform.store
        store.create_plan("p1", "t", None, 100, 0, 0, "x",
                          flags_json=json.dumps({"can_server_terminal": True, "terminal_mem_mb": 256}))
        u = app.state.platform.auth.create_user("e2e@x.com", "pw123456", role="user", plan_id="p1")
        uid = str(u["id"])
        app.state.platform.supervisor._workers[uid] = SimpleNamespace(
            token="tok", user_id=uid, proc=SimpleNamespace(poll=lambda: None))
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=60) as c:
            body = {"tool": "terminal", "args": {"command": "echo $((6*7)) && pwd"}}
            h = {"Authorization": "Bearer tok"}
            assert (await c.post("/internal/bridge/dispatch", json=body, headers=h)).status_code == 409
            r = await c.post("/internal/bridge/dispatch", json={**body, "confirmed": True}, headers=h)
            out = r.json()
            assert r.status_code == 200 and out["ok"], out
            assert out["result"]["stdout"].split() == ["42", "/workspace"]
            assert out["result"]["executed_on"]["kind"] == "server"
            assert (Path(u["home_path"]) / "terminal-workspace").is_dir()
        assert app.state.platform.store.list_terminal_audit()[0]["status"] == "ok"
    finally:
        server.should_exit = True
        await asyncio.sleep(0.3)
        await app.state.platform.terminal_sandbox.remove(uid)
