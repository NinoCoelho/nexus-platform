# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Terminal — stage 3: long-running jobs in the sandbox (`terminal_job`)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from nexus_platform_server.terminal_sandbox import (
    SandboxBusy,
    TerminalPolicy,
    TerminalSandbox,
    terminal_policy,
)
from nexus_platform_worker.bridge import make_bridge_proxy
from nexus_platform_worker.local_tools import (
    TERMINAL_JOB_DESCRIPTION,
    register_terminal_job_tool,
)

from test_terminal_sandbox import FakeDocker, FakeSandbox, _dispatch, _serve, _user


async def _stop(server):
    server.should_exit = True
    await asyncio.sleep(0.1)


def _jobs_policy(**kw) -> TerminalPolicy:
    return TerminalPolicy(max_jobs=2, **kw)


# --- policy ------------------------------------------------------------------
def test_policy_jobs_are_opt_in_and_clamped():
    base = {"can_server_terminal": True}
    assert terminal_policy({"flags_json": json.dumps(base)}).max_jobs == 0
    p = terminal_policy({"flags_json": json.dumps({**base, "terminal_max_jobs": 99, "terminal_job_timeout_s": 5})})
    assert p.max_jobs == 4 and p.job_timeout_s == 60


# --- sandbox (docker falso) ------------------------------------------------------
class JobDocker(FakeDocker):
    """exec -d devolve 0; `cat .exit` e `tail` respondem conforme o estado."""

    def __init__(self):
        super().__init__()
        self.exit_text = b""
        self.log = b"tick 0\ntick 1\n"

    async def __call__(self, *args, timeout=None):
        if args[0] == "exec" and "-d" in args:
            self.calls.append(args)
            return 0, b"", b""
        if args[0] == "exec" and args[-2:-1] == ("-c",) and ".exit" in args[-1] and "cat" in args[-1]:
            self.calls.append(args)
            return (0 if self.exit_text else 1), self.exit_text, b""
        if args[0] == "exec" and "tail -c" in args[-1]:
            self.calls.append(args)
            since = int(args[-1].split("tail -c +")[1].split(" ")[0]) - 1
            return 0, self.log[since:], b""
        return await super().__call__(*args, timeout=timeout)


async def test_job_lifecycle_and_log_cursor(tmp_path: Path):
    fake = JobDocker()
    sb = TerminalSandbox(docker=fake)
    job = await sb.start_job(user_id="u1", command="npm run dev", cwd=None, workspace=tmp_path,
                             policy=_jobs_policy())
    jid = job["job_id"]
    assert job["state"] == "running" and len(jid) == 12
    started = next(c for c in fake.calls if c[0] == "exec" and "-d" in c)
    assert "NEXUS_JOB_CMD=npm run dev" in started and f"NEXUS_OP=job-{jid}" in started
    assert "$NEXUS_JOB_CMD" in started[-1]  # the command goes via env, never interpolated in the wrapper

    first = await sb.job_logs("u1", jid)
    assert first["output"] == "tick 0\ntick 1\n" and first["next_since"] == 14 and first["state"] == "running"
    fake.log += b"tick 2\n"
    again = await sb.job_logs("u1", jid, since=first["next_since"])
    assert again["output"] == "tick 2\n" and again["next_since"] == 21  # reattaches by cursor

    fake.exit_text = b"0\n"
    done = await sb.job_logs("u1", jid, since=21)
    assert done["state"] == "finished" and done["exit_code"] == 0
    assert (await sb.list_jobs("u1"))[0]["state"] == "finished"


async def test_job_ownership_and_id_validation(tmp_path: Path):
    sb = TerminalSandbox(docker=JobDocker())
    job = await sb.start_job(user_id="u1", command="x", cwd=None, workspace=tmp_path, policy=_jobs_policy())
    with pytest.raises(KeyError):
        await sb.job_logs("u2", job["job_id"])  # another user does not see the job
    for bad in ("../../etc/passwd", "", "ZZZZZZZZZZZZ", "abc"):
        with pytest.raises(KeyError):
            await sb.job_logs("u1", bad)
    assert await sb.list_jobs("u2") == []


async def test_job_limit_counts_only_live_jobs(tmp_path: Path):
    fake = JobDocker()
    sb = TerminalSandbox(docker=fake)
    pol = TerminalPolicy(max_jobs=1)
    j1 = await sb.start_job(user_id="u1", command="a", cwd=None, workspace=tmp_path, policy=pol)
    with pytest.raises(SandboxBusy):
        await sb.start_job(user_id="u1", command="b", cwd=None, workspace=tmp_path, policy=pol)
    fake.exit_text = b"0"  # o primeiro terminou → libera a vaga
    j2 = await sb.start_job(user_id="u1", command="b", cwd=None, workspace=tmp_path, policy=pol)
    assert j2["job_id"] != j1["job_id"]


async def test_stop_kills_by_op_env_and_marks_stopped(tmp_path: Path):
    fake = JobDocker()
    sb = TerminalSandbox(docker=fake)
    job = await sb.start_job(user_id="u1", command="a", cwd=None, workspace=tmp_path, policy=_jobs_policy())
    view = await sb.stop_job("u1", job["job_id"])
    assert view["state"] == "stopped"
    kill = [c for c in fake.calls if c[0] == "exec" and "kill -9" in c[-1]]
    assert kill and f"NEXUS_OP=job-{job['job_id']}" in kill[0][-1]


async def test_sweep_keeps_container_with_a_live_job(tmp_path: Path):
    fake = JobDocker()
    sb = TerminalSandbox(docker=fake, idle_secs=0)
    job = await sb.start_job(user_id="u1", command="a", cwd=None, workspace=tmp_path, policy=_jobs_policy())
    assert await sb.sweep() == []  # live job: does not remove the container
    await sb.stop_job("u1", job["job_id"])
    assert await sb.sweep() == ["u1"]


# --- gateway -----------------------------------------------------------------------
class JobSandbox(FakeSandbox):
    def __init__(self):
        super().__init__()
        self.stopped: list[str] = []

    async def start_job(self, **kw):
        self.execs.append(kw)
        return {"job_id": "abc123abc123", "state": "running", "exit_code": None,
                "command": kw["command"], "cwd": kw["cwd"] or "/workspace", "running_s": 0}

    async def list_jobs(self, user_id):
        return [{"job_id": "abc123abc123", "state": "running"}]

    async def job_logs(self, user_id, job_id, since=0, max_bytes=0):
        if job_id != "abc123abc123":
            raise KeyError(job_id)
        return {"job_id": job_id, "state": "running", "output": "tick", "next_since": since + 4}

    async def stop_job(self, user_id, job_id):
        if job_id != "abc123abc123":
            raise KeyError(job_id)
        self.stopped.append(job_id)
        return {"job_id": job_id, "state": "stopped", "command": "npm run dev"}


async def test_gateway_job_flow(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True, "terminal_max_jobs": 2})
        fake = JobSandbox()
        app.state.platform.terminal_sandbox = fake
        start = {"tool": "terminal_job", "args": {"action": "start", "command": "npm run dev", "cwd": "app"}}
        r = await _dispatch(port, start)
        assert r.status_code == 409 and fake.execs == []
        err = r.json()["error"]
        assert err["code"] == "confirmation_required" and err["options"] == ["server", "cancel"]
        assert "BACKGROUND" in err["message"]

        r = await _dispatch(port, {**start, "confirmed": True})
        out = r.json()
        assert r.status_code == 200 and out["result"]["job_id"] == "abc123abc123"
        assert fake.execs[0]["cwd"] == "/workspace/app" and out["result"]["executed_on"]["kind"] == "server"

        r = await _dispatch(port, {"tool": "terminal_job", "args": {"action": "list"}})
        assert r.json()["result"]["jobs"][0]["job_id"] == "abc123abc123"  # no confirmation
        r = await _dispatch(port, {"tool": "terminal_job", "args": {"action": "logs", "job_id": "abc123abc123", "since": 10}})
        assert r.json()["result"]["output"] == "tick" and r.json()["result"]["next_since"] == 14
        r = await _dispatch(port, {"tool": "terminal_job", "args": {"action": "logs", "job_id": "nope"}})
        assert r.status_code == 404 and r.json()["error"]["code"] == "job_not_found"
        r = await _dispatch(port, {"tool": "terminal_job", "args": {"action": "stop", "job_id": "abc123abc123"}})
        assert r.json()["result"]["state"] == "stopped" and fake.stopped == ["abc123abc123"]
        r = await _dispatch(port, {"tool": "terminal_job", "args": {"action": "wat"}})
        assert r.status_code == 400
        statuses = [a["status"] for a in app.state.platform.store.list_terminal_audit()]
        assert "job_started" in statuses and "job_stopped" in statuses
    finally:
        await _stop(server)


@pytest.mark.parametrize("flags", [None, {"can_server_terminal": True}, {"can_server_terminal": True, "terminal_max_jobs": 0},
                                   {"terminal_max_jobs": 2}])
async def test_jobs_denied_without_group_permission(tmp_path: Path, flags):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, flags)
        fake = JobSandbox()
        app.state.platform.terminal_sandbox = fake
        r = await _dispatch(port, {"tool": "terminal_job", "confirmed": True,
                                   "args": {"action": "start", "command": "x"}})
        assert r.status_code == 403 and r.json()["error"]["code"] == "terminal_jobs_not_enabled"
        assert fake.execs == []
    finally:
        await _stop(server)


# --- worker -------------------------------------------------------------------------
def test_stub_registration_declares_the_tool():
    registered = []
    reg = SimpleNamespace(has=lambda n: False, register=registered.append, _handlers={})
    assert register_terminal_job_tool(reg, gateway_url="http://gw", instance_token="t") is True
    spec = registered[0].tool
    assert spec.name == "terminal_job" and spec.parameters["properties"]["action"]["enum"] == ["start", "list", "logs", "stop"]
    assert "reattach" in TERMINAL_JOB_DESCRIPTION
    # idempotent / no gateway
    assert register_terminal_job_tool(SimpleNamespace(has=lambda n: True), gateway_url="http://gw", instance_token="t") is False
    assert register_terminal_job_tool(reg, gateway_url="", instance_token="t") is False


async def test_worker_proxy_confirms_job_start_and_never_for_logs(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, {"can_server_terminal": True, "terminal_max_jobs": 2})
        app.state.platform.terminal_sandbox = JobSandbox()
        asked: list[dict] = []

        async def approve(info):
            asked.append(info)
            return None

        proxy = make_bridge_proxy(f"http://127.0.0.1:{port}", "inst-tok", "terminal_job", approve)
        out = json.loads(await proxy({"action": "start", "command": "npm run dev"}))
        assert out["ok"] and out["result"]["job_id"] == "abc123abc123" and len(asked) == 1
        assert asked[0]["options"] == ["server", "cancel"]
        out = json.loads(await proxy({"action": "logs", "job_id": "abc123abc123"}))
        assert out["result"]["output"] == "tick" and len(asked) == 1  # logs does not ask
    finally:
        await _stop(server)


def test_network_mode_reflete_o_que_o_sandbox_alcanca():
    from nexus_platform_server.terminal_dispatch import _network_mode
    from nexus_platform_server.terminal_sandbox import TerminalPolicy

    assert _network_mode(TerminalPolicy()) == "none"
    assert _network_mode(TerminalPolicy(network=True)) == "open"
    assert _network_mode(TerminalPolicy(egress_allow=["example.com"])) == "filtered"
    # a lista vence a rede total (mais restritivo)
    assert _network_mode(TerminalPolicy(network=True, egress_allow=["example.com"])) == "filtered"
