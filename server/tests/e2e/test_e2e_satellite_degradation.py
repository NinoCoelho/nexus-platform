# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""E2E of the THREE satellite degradation paths (§14 block A item 5; §14.1).

FAKE satellite (test WebSocket speaking the relay protocol), FAKE LLM,
real gateway/worker in a temporary directory:

  1. NO satellite installed/on (bridge off, the default): the local tools
     do not even exist in the worker; the `requires: satellite` skill stays in the
     catalog marked [unavailable] WITH the reason, and the agent receives a
     graceful refusal (not "tool not found").
  2. satellite CONFIGURED (bridge on, plan allows) but OFFLINE: the
     dispatch parks the operation (device_offline + pending_ops); the live
     capabilities state becomes "available" on connect and goes back to "offline"
     on disconnect (no respawn); the dequeue runs the parked op.
  3. satellite offline/terminal → FALLBACK to the server sandbox when
     enabled (can_server_terminal): confirmation, executed_on=server, and
     a satellite refusal NEVER falls back to the server.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from e2e_support import (
    SEED,
    invite_and_accept,
    master_token,
    stream_chat,
    system_prompts,
    tool_messages,
    _start_gateway,
    _stop_gateway,
)

SAT_TOKEN = "sat-e2e-token-xyz"


def _capability_state(gw, uid: str) -> dict:
    f = gw.data_dir / "users" / uid / ".nexus-platform" / "capability-state.json"
    return json.loads(f.read_text(encoding="utf-8"))


async def _plan(gw, master: str, **flags) -> str:
    async with gw.client(master) as m:
        r = await m.post("/admin/plans", json={
            "name": f"p-{len(flags)}-{id(flags)}", "quota_monthly_usd": 50.0,
            "gate_weekly_pct": 100, "flags": flags})
        assert r.status_code in (200, 201), r.text
        return str(r.json()["id"])


@pytest.mark.timeout(600)
async def test_path1_no_satellite_installed_tools_absent_skill_marked(tmp_path: Path):
    gw = await _start_gateway(
        tmp_path, seed_skills=SEED,
        tool_script=[
            {"tool": "skill_view", "arguments": {"name": "coding-agents"}},
            {"content": "path1-ok"},
        ],
    )
    try:
        master = await master_token(gw)
        plan = await _plan(gw, master)
        token, uid = await invite_and_accept(gw, master, "solo@corp.com", plan)
        async with gw.client(token) as u:
            frames, _ = await stream_chat(u, "use o coding-agents", model="platform-test")
            assert "path1-ok" in json.dumps(frames, ensure_ascii=False)
        # (a) local tools do not even exist in the worker registry
        reg = gw.data_dir / "ipc" / f"{uid}.registry.json"
        tools = set(json.loads(reg.read_text())["tools"])
        from nexus_platform_worker.local_tools import LOCAL_TOOLS
        assert not (LOCAL_TOOLS & tools), LOCAL_TOOLS & tools
        # (b) capability state: none, with the host reason
        st = _capability_state(gw, uid)
        assert st["capabilities"] == [] and st["reasons"].get("satellite")
        # (c) catalog: skill listed [unavailable] + reason; skill_view refuses with the reason
        prompt = "\n".join(system_prompts(gw))
        assert "coding-agents" in prompt and "[unavailable]" in prompt
        refusal = [t for t in tool_messages(gw) if "coding-agents" in t][-1]
        assert "satellite" in refusal.lower()
        assert "tool not found" not in refusal.lower()
        # (d) the agent has no way to trigger the terminal: dispatch without a tool → nothing parked
        conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
        assert conn.execute("SELECT COUNT(*) FROM pending_ops").fetchone()[0] == 0
        conn.close()
        # (e) the skills API exposes the state to the user
        async with gw.client(token) as u:
            sk = {s["name"]: s for s in (await u.get("/api/skills")).json()["skills"]}
            assert "coding-agents" in sk
    finally:
        await _stop_gateway(gw)


@pytest.mark.timeout(600)
async def test_path2_configured_but_offline_parks_then_satellite_executes(tmp_path: Path):
    gw = await _start_gateway(
        tmp_path, seed_skills=SEED, bridge_tools=["terminal", "filesystem"],
        tool_script=[
            {"tool": "terminal", "arguments": {"command": "ls"}},
            {"content": "path2-ok"},
            {"content": "path2-ok"},
        ],
    )
    try:
        master = await master_token(gw)
        plan = await _plan(gw, master)  # no flag ⇒ satellite allowed
        token, uid = await invite_and_accept(gw, master, "dev@corp.com", plan)

        async with gw.client(token) as u:
            frames, _ = await stream_chat(u, "rode ls", model="platform-test")
        blob = json.dumps(frames, ensure_ascii=False)
        assert "device_offline" in blob, blob[:500]
        conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM pending_ops WHERE user_id=? AND status='queued'", (uid,)).fetchone()
        conn.close()
        assert row is not None, "a op deveria estar parkada"
        op_id = row["op_id"]
        # offline: the capability stays unavailable (offers to configure, not to execute)
        assert _capability_state(gw, uid)["capabilities"] == []

        from nexus_platform_server.security import sha256_hex
        conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
        conn.execute(
            "INSERT INTO devices(device_id, user_id, name, kind, token_hash, created_at)"
            " VALUES('dev-e2e', ?, 'notebook', 'satellite', ?, datetime('now'))",
            (uid, sha256_hex(SAT_TOKEN)))
        conn.commit()
        conn.close()

        import websockets
        ws = await websockets.connect(f"ws://127.0.0.1:{gw.port}/relay/ws?token={SAT_TOKEN}")
        hello = {"protocol_version": 1, "type": "hello", "msg_id": "h", "ts": "t",
                 "device_id": "dev-e2e", "app_version": "0.1.0", "os": "mac"}
        await ws.send(json.dumps(hello))
        assert json.loads(await asyncio.wait_for(ws.recv(), 10))["type"] == "hello_ack"
        dq = json.loads(await asyncio.wait_for(ws.recv(), 10))
        assert dq["type"] == "pending_dequeue" and dq["ops"][0]["op_id"] == op_id
        # the satellite connected: live state changes WITHOUT a worker respawn
        for _ in range(40):
            if _capability_state(gw, uid)["capabilities"] == ["satellite"]:
                break
            await asyncio.sleep(0.25)
        assert _capability_state(gw, uid)["capabilities"] == ["satellite"]

        await ws.send(json.dumps({"protocol_version": 1, "type": "pending_ack", "msg_id": "pa",
                                  "ts": "t", "op_id": op_id, "decision": "executing"}))
        call = dq["ops"][0]["call"]
        await ws.send(json.dumps({"protocol_version": 1, "type": "tool_result", "msg_id": "tr",
                                  "ts": "t", "call_id": call["call_id"], "ok": True,
                                  "result": {"exit_code": 0, "stdout": "a.txt"}}))
        for _ in range(40):
            conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
            st = conn.execute("SELECT status FROM pending_ops WHERE op_id=?", (op_id,)).fetchone()
            conn.close()
            if st and st[0] == "executed":
                break
            await asyncio.sleep(0.25)
        assert st and st[0] == "executed"

        # disconnects: goes back to "offline" without a respawn
        await ws.close()
        for _ in range(40):
            if _capability_state(gw, uid)["capabilities"] == []:
                break
            await asyncio.sleep(0.25)
        assert _capability_state(gw, uid)["capabilities"] == []
    finally:
        await _stop_gateway(gw)


async def test_path3_offline_satellite_falls_back_to_server_sandbox(tmp_path: Path):
    """In-process (ASGI/uvicorn local, FAKE sandbox): the real worker
    (`make_bridge_proxy`) talks to the real gateway."""
    from nexus_platform_server.security import sha256_hex
    from nexus_platform_worker.bridge import APPROVE_WAIT, make_bridge_proxy
    from test_terminal_sandbox import FakeSandbox, _dispatch, _serve, _user

    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, {"can_server_terminal": True})
        platform = app.state.platform
        fake = FakeSandbox()
        platform.terminal_sandbox = fake
        platform.store.create_device("d-off", uid, "Notebook", "satellite", sha256_hex("x"))

        # offline + enabled: the gateway offers server/wait/cancel and does NOT execute before confirmation
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "make test"}})
        err = r.json()["error"]
        assert r.status_code == 409 and err["code"] == "confirmation_required"
        assert set(err["options"]) == {"server", "wait", "cancel"}
        assert err["device_name"] == "Notebook" and err["destination"] == "server"
        assert fake.execs == []

        # the user picks the server (real worker: bridge proxy) ⇒ server sandbox
        proxy = make_bridge_proxy(f"http://127.0.0.1:{port}", "inst-tok", "terminal",
                                  approve=_const(None))
        out = json.loads(await proxy({"command": "make test"}))
        assert out["result"]["executed_on"]["kind"] == "server", out
        assert [e["command"] for e in fake.execs] == ["make test"]
        audit = platform.store.list_terminal_audit()
        assert audit and audit[0]["destination"] == "server"

        # satellite connects: the next op goes to the satellite and the refusal does NOT fall back to the server
        hub = platform.relay_hub
        hub._user_of["d-off"] = uid
        hub._conns["d-off"] = SimpleNamespace()

        async def _send(ws, frame):
            cid = json.loads(frame)["call_id"]
            hub._pending[cid].set_result({"ok": False, "call_id": cid,
                                          "error": {"code": "rejected", "message": "no"}})

        hub._send = _send  # type: ignore[method-assign]
        before = len(fake.execs)
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "rm -rf x"}})
        assert r.json()["ok"] is False and r.json()["error"]["code"] == "rejected"
        assert len(fake.execs) == before

        # "wait for the computer" parks and does not use the sandbox
        hub._conns.pop("d-off")
        hub._user_of.pop("d-off")
        proxy = make_bridge_proxy(f"http://127.0.0.1:{port}", "inst-tok", "terminal",
                                  approve=_const(APPROVE_WAIT))
        out = json.loads(await proxy({"command": "deploy"}))
        assert out["error"]["code"] == "device_offline"
        assert len(fake.execs) == before
        assert len(platform.store.queued_pending_ops_for_user(uid)) >= 1
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)


def _const(v):
    async def _a(info):
        return v

    return _a
