# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Sandbox isolation with REAL Docker — skipped without Docker or without the image.

Image build:  docker build -t nexus-terminal:latest server/terminal-image
"""

from __future__ import annotations

import asyncio
import json
import shlex
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.routes_workflow_python import _BOOTSTRAP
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


pytestmark = pytest.mark.skipif(not _docker_ready(), reason="docker or nexus-terminal image missing")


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

        # does not see the host: no /Users, no other user's home, no Docker socket
        r = await _run(sb, tmp_path, "ls /Users /var/run/docker.sock /run/docker.sock 2>&1", "i4")
        assert r.stdout.count("No such file or directory") == 3

        # network disabled by default
        r = await _run(sb, tmp_path, "curl -m 4 -sS https://example.com 2>&1", "i5")
        assert "Could not resolve host" in r.stdout

        # no effective capability; plan limits applied in the cgroup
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
        assert left.stdout.strip() == "0"  # `[s]` avoids matching pgrep's own line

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


async def test_jobs_with_real_docker(tmp_path: Path):
    sb = TerminalSandbox(image=IMAGE)
    pol = TerminalPolicy(max_jobs=2, job_timeout_s=60)
    try:
        # real service: runs in the background, logs, is reattached by cursor, and is stopped
        job = await sb.start_job(user_id="inttest", cwd=None, workspace=tmp_path / "ws", policy=pol,
                                 command="i=0; while true; do echo tick $i; i=$((i+1)); sleep 0.2; done")
        jid = job["job_id"]
        await asyncio.sleep(1.2)
        first = await sb.job_logs("inttest", jid)
        assert first["state"] == "running" and first["output"].startswith("tick 0\n")
        await asyncio.sleep(0.8)
        more = await sb.job_logs("inttest", jid, since=first["next_since"])
        assert more["output"] and not more["output"].startswith("tick 0\n")  # only what came afterwards
        assert more["next_since"] > first["next_since"]
        assert (await sb.list_jobs("inttest"))[0]["job_id"] == jid

        # another user does not see the job either
        with pytest.raises(KeyError):
            await sb.stop_job("outro", jid)

        stopped = await sb.stop_job("inttest", jid)
        assert stopped["state"] == "stopped"
        left = await _run(sb, tmp_path, "pgrep -f '[w]hile true' | wc -l", "j1")
        assert left.stdout.strip() == "0"  # the whole tree died

        # the command goes via env: quotes, $ and ; do not escape the wrapper; the exit code is recorded
        quirky = await sb.start_job(user_id="inttest", cwd=None, workspace=tmp_path / "ws", policy=pol,
                                    command="echo \"a b\" 'c' $HOME; echo \"$((6*7))\"; exit 3")
        await asyncio.sleep(1.0)
        res = await sb.job_logs("inttest", quirky["job_id"])
        assert res["output"] == "a b c /workspace\n42\n"
        assert res["state"] == "finished" and res["exit_code"] == 3

        # the job's timeout ends the service on its own
        short = await sb.start_job(user_id="inttest", cwd=None, workspace=tmp_path / "ws",
                                   policy=TerminalPolicy(max_jobs=2, job_timeout_s=2), command="sleep 60")
        await asyncio.sleep(4.5)
        view = (await sb.job_logs("inttest", short["job_id"]))
        assert view["state"] == "finished" and view["exit_code"] == 124
    finally:
        await sb.remove("inttest")


async def test_filtered_network_with_real_docker(tmp_path: Path):
    """Internal network + sidecar: only the list passes; direct bypass and SSRF are blocked."""
    import json as _json

    sb = TerminalSandbox(image=IMAGE, egress_dir=tmp_path / "egress")
    allow = TerminalPolicy(egress_allow=("example.com",))

    async def sh(cmd, op, policy=allow, user="egtest"):
        return await sb.exec(user_id=user, op_id=op, command=cmd, cwd=None, timeout_s=30,
                             workspace=tmp_path / f"ws-{user}", policy=policy)

    try:
        ok = await sh("curl -sS -m 15 -o /dev/null -w '%{http_code}' https://example.com", "e1")
        assert ok.stdout.strip() == "200", (ok.stdout, ok.stderr)

        denied = await sh("curl -sS -m 15 -o /dev/null https://www.wikipedia.org 2>&1; echo rc=$?", "e2")
        assert "403" in denied.stdout and "rc=0" not in denied.stdout  # CONNECT refused by the proxy

        # bypassing the proxy does not work: the network is internal (no DNS/route to the outside)
        bypass = await sh("curl --noproxy '*' -sS -m 6 https://example.com 2>&1; echo rc=$?", "e3")
        assert "rc=0" not in bypass.stdout
        by_ip = await sh("curl --noproxy '*' -sS -m 6 -k https://93.184.216.34 2>&1; echo rc=$?", "e4")
        assert "rc=0" not in by_ip.stdout
        # neither the gateway (host) nor other containers are directly reachable
        host = await sh("curl --noproxy '*' -sS -m 5 http://host.docker.internal:18900/healthz 2>&1; echo rc=$?", "e5")
        assert "rc=0" not in host.stdout
        # the sandbox does not see the rules (nor other users' tokens)
        assert "No such file" in (await sh("ls /egress 2>&1", "e6")).stdout

        # SSRF: even if the admin lists internal destinations, the proxy does not connect
        ssrf = TerminalPolicy(egress_allow=("172.17.0.1:*", "localhost:*", "169.254.169.254:*", "host.docker.internal:*"))
        for i, url in enumerate(("http://172.17.0.1:18900/healthz", "http://localhost:18900/", "http://169.254.169.254/")):
            r = await sh(f"curl -sS -m 8 -o /dev/null -w '%{{http_code}}' {url} 2>&1; echo rc=$?", f"s{i}", ssrf, "egssrf")
            # http:// ⇒ the proxy responds 403 as an HTTP response (curl exits 0 but the code is 403)
            assert r.stdout.startswith("403"), (url, r.stdout)

        # the list changes without restarting anything
        await sh("true", "e7", TerminalPolicy(egress_allow=("example.org",)))
        after = await sh("curl -sS -m 15 -o /dev/null https://example.com 2>&1; echo rc=$?", "e8",
                         TerminalPolicy(egress_allow=("example.org",)))
        assert "rc=0" not in after.stdout

        logs = subprocess.run(["docker", "logs", "nexus-term-egress"], capture_output=True, text=True).stdout
        decisions = [_json.loads(ln) for ln in logs.splitlines() if ln.startswith("{")]
        assert any(d.get("decision") == "allow" and d.get("host") == "example.com" for d in decisions)
        assert any(d.get("decision") == "deny" and "anti-SSRF" in str(d.get("reason")) for d in decisions)
        assert any(d.get("decision") == "deny" and "allowed list" in str(d.get("reason")) for d in decisions)
    finally:
        await sb.remove("egtest")
        await sb.remove("egssrf")
        await sb.shutdown()
        subprocess.run(["docker", "network", "rm", "nexus-term-internal"], capture_output=True)


async def test_workflow_python_bootstrap_with_real_docker(tmp_path: Path):
    """The ``python`` workflow stage: script and inputs on stdin, result after the marker."""
    sb = TerminalSandbox(image=IMAGE)
    try:
        r = await sb.exec(
            user_id="inttest", op_id="py1", command=f"python -I -c {shlex.quote(_BOOTSTRAP)}",
            cwd=None, timeout_s=20, workspace=tmp_path / "ws", policy=TerminalPolicy(),
            stdin=json.dumps({"code": "result = inputs['a'] + 1", "inputs": {"a": 1}, "marker": "M:"}).encode(),
        )
        assert r.ok and r.stdout == "\nM:2"
    finally:
        await sb.remove("inttest")
