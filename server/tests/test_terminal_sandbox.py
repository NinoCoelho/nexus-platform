# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Terminal on the server (stage 1): plan policy, container security
posture, execution/spill/timeout, routing in the bridge and confirmation in the chat.

No Docker: ``TerminalSandbox`` receives a fake ``docker`` function. The isolation test
with real Docker is in test_terminal_sandbox_integration.py.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.terminal_sandbox import (
    _container_uid_gid,
    ExecResult,
    SandboxBusy,
    TerminalPolicy,
    TerminalSandbox,
    terminal_policy,
)


# --- plan policy ----------------------------------------------------
def test_policy_off_by_default_and_clamped():
    assert terminal_policy(None) is None
    assert terminal_policy({"flags_json": "{}"}) is None
    assert terminal_policy({"flags_json": json.dumps({"can_server_terminal": False})}) is None
    p = terminal_policy(
        {"flags_json": json.dumps({"can_server_terminal": True, "terminal_cpu": 99,
                                   "terminal_mem_mb": "lixo", "terminal_network": True})}
    )
    assert p == TerminalPolicy(cpu=8.0, mem_mb=512, timeout_s=120, network=True, max_concurrent=2)


# --- docker falso -----------------------------------------------------------
class FakeDocker:
    def __init__(self, exec_result=(0, b"ok\n", b"")):
        self.calls: list[tuple] = []
        self.exec_result = exec_result
        self.running = False

    async def __call__(self, *args, timeout=None):
        self.calls.append(args)
        if args[0] == "image":
            return 0, b"", b""
        if args[0] == "inspect":
            return 0, (b"true" if self.running else b"false"), b""
        if args[0] == "run":
            self.running = True
            return 0, b"cid", b""
        if args[0] == "exec":
            return self.exec_result
        return 0, b"", b""


def _policy(**kw) -> TerminalPolicy:
    return TerminalPolicy(**kw)


def test_run_args_security_posture(tmp_path: Path):
    sb = TerminalSandbox(docker=FakeDocker())
    args = sb.run_args("u1", tmp_path / "ws", _policy())
    flat = " ".join(args)
    for needle in ("--cap-drop ALL", "no-new-privileges", "--read-only",
                   "--network none", "--pids-limit", "--memory-swap"):
        assert needle in flat, needle
    assert "docker.sock" not in flat
    assert flat.count("-v ") == 1  # a single bind mount
    assert f"{tmp_path / 'ws'}:/workspace:rw" in flat
    # network only when the plan allows
    assert "--network bridge" in " ".join(sb.run_args("u1", tmp_path, _policy(network=True)))


def test_container_name_rejects_path_tricks():
    with pytest.raises(ValueError):
        TerminalSandbox.container_name("../x")


async def test_exec_runs_in_workspace_and_spills_big_output(tmp_path: Path):
    big = b"x" * 40_000
    fake = FakeDocker(exec_result=(0, big, b"warn"))
    sb = TerminalSandbox(docker=fake)
    res = await sb.exec(user_id="u1", op_id="op1", command="echo hi", cwd=None, timeout_s=30,
                        workspace=tmp_path / "ws", policy=_policy(), spill_dir=tmp_path / "cache")
    assert res.ok and res.exit_code == 0 and res.truncated
    assert len(res.stdout) == 16_000 and res.stdout_ref == "vault://.tool-cache/terminal-op1-stdout.txt"
    assert (tmp_path / "cache" / "terminal-op1-stdout.txt").read_text() == big.decode()
    assert res.stderr == "warn" and res.stderr_ref is None
    # container created with the policy and the command went through `timeout` inside it
    assert any(c[0] == "run" for c in fake.calls)
    ex = next(c for c in fake.calls if c[0] == "exec")
    assert "timeout" in ex and ex[-3:] == ("sh", "-c", "echo hi")
    assert "NEXUS_OP=op1" in ex


async def test_exec_timeout_code_and_clamp(tmp_path: Path):
    fake = FakeDocker(exec_result=(124, b"", b""))
    sb = TerminalSandbox(docker=fake)
    res = await sb.exec(user_id="u1", op_id="op2", command="sleep 99", cwd=None, timeout_s=9999,
                        workspace=tmp_path, policy=_policy(timeout_s=5))
    assert res.timed_out and not res.ok and res.exit_code is None
    ex = next(c for c in fake.calls if c[0] == "exec")
    assert ex[ex.index("timeout") + 3] == "5"  # plan ceiling, not the requested one


async def test_busy_when_concurrency_limit_reached(tmp_path: Path):
    gate = asyncio.Event()

    class Slow(FakeDocker):
        async def __call__(self, *args, timeout=None):
            if args[0] == "exec":
                await gate.wait()
            return await super().__call__(*args, timeout=timeout)

    sb = TerminalSandbox(docker=Slow())
    kw = dict(user_id="u1", command="x", cwd=None, timeout_s=5, workspace=tmp_path,
              policy=_policy(max_concurrent=1))
    first = asyncio.create_task(sb.exec(op_id="a", **kw))
    await asyncio.sleep(0.05)
    with pytest.raises(SandboxBusy):
        await sb.exec(op_id="b", **kw)
    gate.set()
    await first


async def test_sweep_removes_idle_containers(tmp_path: Path):
    fake = FakeDocker()
    sb = TerminalSandbox(docker=fake, idle_secs=0)
    await sb.exec(user_id="u1", op_id="a", command="x", cwd=None, timeout_s=5,
                  workspace=tmp_path, policy=_policy())
    assert await sb.sweep() == ["u1"]
    assert ("rm", "-f", "nexus-term-u1") in fake.calls


# --- roteamento no gateway --------------------------------------------------
class FakeSandbox:
    image = "fake"

    async def available(self):
        return self._available

    @staticmethod
    def container_name(uid):
        return f"nexus-term-{uid}"

    hold: asyncio.Event | None = None

    def __init__(self, available=True):
        self._available = available
        self.execs: list[dict] = []
        self.cancelled: list[str] = []
        self._cancel_evt = asyncio.Event()

    async def cancel(self, op_id):
        self.cancelled.append(op_id)
        self._cancel_evt.set()

    async def exec(self, **kw):
        self.execs.append(kw)
        if kw.get("on_chunk") is not None:  # streaming parcial (tool_progress)
            kw["on_chunk"]("stdout", b"hel")
            kw["on_chunk"]("stdout", b"lo\n")
        if self.hold is not None:  # "long" command until the cancel arrives
            await self._cancel_evt.wait()
            return ExecResult(ok=False, exit_code=None, cancelled=True, error="cancelado")
        return ExecResult(ok=True, exit_code=0, stdout="hello\n", duration_ms=7)


async def _serve(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform", sweep_secs=9999, bridge_tools=["terminal"]))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.05)
    return app, server, int(server.servers[0].sockets[0].getsockname()[1])


def _user(app, flags: dict | None):
    store = app.state.platform.store
    plan_id = None
    if flags is not None:
        plan_id = "p-term"
        store.create_plan(plan_id, "term", None, 100, 0, 0, "x", flags_json=json.dumps(flags))
    u = app.state.platform.auth.create_user("t@x.com", "pw123456", role="user", plan_id=plan_id)
    uid = str(u["id"])
    app.state.platform.supervisor._workers[uid] = SimpleNamespace(
        token="inst-tok", user_id=uid, proc=SimpleNamespace(poll=lambda: None)
    )
    return uid


async def _dispatch(port, body):
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as c:
        return await c.post("/internal/bridge/dispatch", json=body,
                            headers={"Authorization": "Bearer inst-tok"})


async def test_server_terminal_requires_confirmation_then_runs(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        body = {"tool": "terminal", "args": {"command": " ls -la ", "cwd": "~/proj", "env": {"K": "V"}}}
        r = await _dispatch(port, body)
        assert r.status_code == 409
        err = r.json()["error"]
        assert err["code"] == "confirmation_required" and err["destination"] == "server"
        assert err["command"] == "ls -la" and err["cwd"] == "/workspace/proj"
        assert fake.execs == []  # nothing executed without confirmation

        r = await _dispatch(port, {**body, "confirmed": True})
        assert r.status_code == 200
        out = r.json()
        assert out["ok"] and out["result"]["stdout"] == "hello\n"
        assert out["result"]["executed_on"]["kind"] == "server"
        call = fake.execs[0]
        assert call["command"] == "ls -la" and call["cwd"] == "/workspace/proj"
        assert "env" not in call  # secrets never enter the sandbox
        audit = app.state.platform.store.list_terminal_audit()
        assert len(audit) == 1 and audit[0]["user_id"] == uid and audit[0]["status"] == "ok"
        assert audit[0]["command"] == "ls -la" and audit[0]["destination"] == "server"
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)


async def test_confirmed_cannot_be_forged_through_args(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        r = await _dispatch(port, {"tool": "terminal",
                                   "args": {"command": "id", "confirmed": True, "require_approval": False}})
        assert r.status_code == 409 and fake.execs == []
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)


@pytest.mark.parametrize("flags", [None, {"can_server_terminal": False}, {"can_server_terminal": "yes"}])
async def test_plan_without_flag_never_reaches_sandbox(tmp_path: Path, flags):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, flags)
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "id"}, "confirmed": True})
        assert r.status_code == 409 and r.json()["error"]["code"] == "device_offline"
        assert fake.execs == []
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)


async def test_satellite_connected_wins_over_server(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        app.state.platform.relay_hub._user_of["dev-1"] = uid  # satellite "connected"
        sent: list[str] = []

        async def _send(ws, frame):  # unused: we only want to see that it did NOT go to the sandbox
            sent.append(frame)

        app.state.platform.relay_hub._conns["dev-1"] = SimpleNamespace()
        app.state.platform.relay_hub._send = _send  # type: ignore[method-assign]
        task = asyncio.create_task(_dispatch(port, {"tool": "terminal", "args": {"command": "id"},
                                                    "timeout_ms": 300}))
        r = await task
        assert fake.execs == [] and sent  # went to the satellite (which did not answer → timeout)
        assert r.status_code == 504
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)


async def test_cwd_outside_sandbox_and_unavailable(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, {"can_server_terminal": True})
        app.state.platform.terminal_sandbox = FakeSandbox()
        r = await _dispatch(port, {"tool": "terminal", "confirmed": True,
                                   "args": {"command": "ls", "cwd": "/Users/x/proj"}})
        assert r.status_code == 400 and r.json()["error"]["code"] == "cwd_outside_sandbox"
        r = await _dispatch(port, {"tool": "terminal", "confirmed": True,
                                   "args": {"command": "ls", "cwd": "../../etc"}})
        assert r.status_code == 400
        app.state.platform.terminal_sandbox = FakeSandbox(available=False)
        r = await _dispatch(port, {"tool": "terminal", "confirmed": True, "args": {"command": "ls"}})
        assert r.status_code == 503 and r.json()["error"]["code"] == "server_terminal_unavailable"
        app.state.platform.terminal_sandbox = None
        r = await _dispatch(port, {"tool": "terminal", "confirmed": True, "args": {"command": "ls"}})
        assert r.status_code == 503
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)


# --- worker: confirmation in the chat -------------------------------------------
async def test_worker_proxy_asks_then_reposts_confirmed(tmp_path: Path):
    from nexus_platform_worker.bridge import make_bridge_proxy

    app, server, port = await _serve(tmp_path)
    try:
        _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        app.state.platform.terminal_sandbox = fake
        gateway = f"http://127.0.0.1:{port}"
        asked: list[dict] = []

        async def deny(info):
            asked.append(info)
            return json.dumps({"ok": False, "error": {"code": "denied", "message": "no"}})

        async def allow(info):
            asked.append(info)
            return None

        out = await make_bridge_proxy(gateway, "inst-tok", "terminal", deny)({"command": "id"})
        assert json.loads(out)["error"]["code"] == "denied" and fake.execs == []
        assert asked[0]["destination"] == "server" and asked[0]["command"] == "id"

        out = await make_bridge_proxy(gateway, "inst-tok", "terminal", allow)(
            {"command": "id", "confirmed": True}  # forged by the model: discarded and the question happens
        )
        assert json.loads(out)["ok"] is True and len(asked) == 2
        assert len(fake.execs) == 1
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)


async def test_client_disconnect_cancels_the_running_command(tmp_path: Path):
    """Stop in the UI → worker closes the connection → the gateway kills the command in the sandbox."""
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, {"can_server_terminal": True})
        fake = FakeSandbox()
        fake.hold = asyncio.Event()
        app.state.platform.terminal_sandbox = fake
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=1.0) as c:
            with pytest.raises(httpx.ReadTimeout):
                await c.post("/internal/bridge/dispatch",
                             json={"tool": "terminal", "confirmed": True, "args": {"command": "sleep 99"}},
                             headers={"Authorization": "Bearer inst-tok"})
        for _ in range(40):
            if fake.cancelled:
                break
            await asyncio.sleep(0.1)
        assert fake.cancelled and fake.execs
        for _ in range(40):  # a auditoria registra o cancelamento
            audit = app.state.platform.store.list_terminal_audit()
            if audit:
                break
            await asyncio.sleep(0.1)
        assert audit and audit[0]["status"] == "cancelled"
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)


async def test_sandbox_cancel_reports_cancelled_not_timeout(tmp_path: Path):
    started = asyncio.Event()
    release = asyncio.Event()

    class Blocking(FakeDocker):
        async def __call__(self, *args, timeout=None):
            if args[0] == "exec" and "sh" in args and "-c" in args and "timeout" in args:
                started.set()
                await release.wait()
                return 137, b"", b""  # kill -9 from the cancel
            return await super().__call__(*args, timeout=timeout)

    sb = TerminalSandbox(docker=Blocking())
    task = asyncio.create_task(sb.exec(user_id="u1", op_id="opc", command="sleep 9", cwd=None,
                                       timeout_s=30, workspace=tmp_path, policy=_policy()))
    await started.wait()
    await sb.cancel("opc")
    release.set()
    res = await task
    assert res.cancelled and not res.timed_out and not res.ok


@pytest.mark.parametrize(
    "security, user",
    [(b"[name=seccomp,profile=builtin name=rootless]", "0:0"), (b"[name=seccomp]", None)],
)
async def test_user_container_owns_workspace_on_rootless(tmp_path: Path, security, user):
    calls: list[tuple] = []

    async def docker(*args, timeout=None, env=None):
        calls.append(args)
        return 0, security if args[0] == "info" else b"", b""

    await TerminalSandbox(docker=docker)._ensure_container("u1", tmp_path / "ws", _policy())
    run = next(a for a in calls if a[0] == "run")
    assert run[run.index("--user") + 1] == (user or _container_uid_gid())
