# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""E2E — degradação do satélite (§14.1): não habilitado / habilitado sem
satélite (park + dequeue) / execução via satélite fake.

Caminhos do §14.1:
  1. NÃO habilitado (can_satellite=false) ⇒ negação limpa, sem park
  2. Habilitado, sem satélite ⇒ tool parka (device_offline + op persistida)
  3. Satélite conecta ⇒ pending_dequeue → pending_ack executing → execução
     → tool_result ⇒ op executed
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest

from conftest import stream_chat
from test_e2e_bloco_a import _master_token
from test_smoke_two_users import (
    GatewayProcess,
    _start_gateway,
    _stop_gateway,
)

SAT_TOKEN = "sat-dev-token-123"


def _uid_for(gw: GatewayProcess, master: str, email: str) -> str:
    async def run() -> str:
        async with gw.client(master) as m:
            users = (await m.get("/admin/users")).json()
        for u in users:
            if u.get("email") == email:
                return str(u["id"])
        return ""

    return asyncio.get_event_loop().run_until_complete(run()) if False else ""


async def _uid(gw: GatewayProcess, master: str, email: str) -> str:
    async with gw.client(master) as m:
        users = (await m.get("/admin/users")).json()
    for u in users:
        if u.get("email") == email:
            return str(u["id"])
    return ""


def _op_row(gw: GatewayProcess, op_id: str) -> dict | None:
    conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT * FROM pending_ops WHERE op_id = ?", (op_id,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


@pytest.mark.timeout(600)
def _trace_tool_events(frames: list) -> list[dict]:
    out: list[dict] = []
    for f in frames:
        if isinstance(f, dict):
            for ev in f.get("trace") or []:
                if isinstance(ev, dict) and ev.get("event") in ("tool_call", "tool_result"):
                    out.append(ev)
    return out


async def test_satellite_degradation_paths(tmp_path: Path):
    gw = await _start_gateway(
        tmp_path,
        tool_script=[{"tool": "terminal", "arguments": {"command": "ls"}}],
        bridge_tools=["terminal", "filesystem", "delegate"],
    )
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            # plano restritivo: can_satellite EXPLICITAMENTE false
            plan_no = (
                await m.post(
                    "/admin/plans",
                    json={
                        "name": "sem-satelite",
                        "quota_monthly_usd": 20.0,
                        "flags": {"can_satellite": False},
                    },
                )
            ).json()
            inv_no = (
                await m.post(
                    "/admin/invites",
                    json={"email": "restrito@corp.com", "plan_id": plan_no["id"], "ttl_hours": 24},
                )
            ).json()
            # plano permitido (sem flag ⇒ default permitido)
            plan_yes = (
                await m.post(
                    "/admin/plans",
                    json={"name": "com-satelite", "quota_monthly_usd": 20.0},
                )
            ).json()
            inv_yes = (
                await m.post(
                    "/admin/invites",
                    json={"email": "cheio@corp.com", "plan_id": plan_yes["id"], "ttl_hours": 24},
                )
            ).json()
        async with gw.client() as anon:
            a1 = await anon.post("/auth/accept", json={"token": inv_no["token"], "password": "pw"})
            a2 = await anon.post("/auth/accept", json={"token": inv_yes["token"], "password": "pw"})
        tok_restricted, tok_full = a1.json()["token"], a2.json()["token"]
        uid_restricted = await _uid(gw, master, "restrito@corp.com")
        uid_full = await _uid(gw, master, "cheio@corp.com")
        assert uid_restricted and uid_full

        # ===== caminho 1: NÃO habilitado ⇒ 403 antes de qualquer park ========
        async with gw.client(tok_restricted) as user:
            frames, _ = await stream_chat(
                user, "rode ls no terminal", model="platform-test"
            )
            reply = json.dumps(frames, ensure_ascii=False)
            tool_events = _trace_tool_events(frames)
            assert any(
                "satellite_not_enabled" in json.dumps(ev, ensure_ascii=False)
                for ev in tool_events
            ), f"degradação sem satellite_not_enabled: {reply[:400]}"
            assert not any(
                f.get("status") in (500, 503) for f in frames if isinstance(f, dict)
            )
        # nenhuma op parkada para o restrito
        conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
        n = conn.execute(
            "SELECT COUNT(*) FROM pending_ops WHERE user_id = ?", (uid_restricted,)
        ).fetchone()[0]
        conn.close()
        assert n == 0

        # ===== caminho 2: habilitado, SEM satélite ⇒ park (device_offline) ===
        async with gw.client(tok_full) as user:
            frames, _ = await stream_chat(
                user, "rode ls no terminal", model="platform-test"
            )
            tool_events = _trace_tool_events(frames)
            assert any(
                "device_offline" in json.dumps(ev, ensure_ascii=False)
                for ev in tool_events
            ), f"sem device_offline: {json.dumps(frames, ensure_ascii=False)[:400]}"
        # a op está parkada (queued) no banco
        conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM pending_ops WHERE user_id = ? AND status = 'queued'",
            (uid_full,),
        ).fetchone()
        conn.close()
        assert row is not None, "op não foi parkada"
        op_id = row["op_id"]

        # ===== caminho 3: satélite conecta ⇒ dequeue → ack → execução ========
        from nexus_platform_server.security import sha256_hex

        dev_hash = sha256_hex(SAT_TOKEN)
        conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
        conn.execute(
            "INSERT INTO devices(device_id, user_id, name, kind, token_hash, created_at)"
            " VALUES('dev-sat', ?, 'notebook', 'satellite', ?, datetime('now'))",
            (uid_full, dev_hash),
        )
        conn.commit()
        conn.close()

        import websockets

        ws = await websockets.connect(
            f"ws://127.0.0.1:{gw.port}/relay/ws?token={SAT_TOKEN}"
        )
        await ws.send(
            json.dumps(
                {
                    "protocol_version": 1,
                    "type": "hello",
                    "msg_id": "h",
                    "ts": "t",
                    "device_id": "dev-sat",
                    "app_version": "0.1.0",
                    "os": "mac",
                }
            )
        )
        ack = json.loads(await asyncio.wait_for(ws.recv(), 10))
        assert ack["type"] == "hello_ack"

        # dequeue com a op parkada
        frame = json.loads(await asyncio.wait_for(ws.recv(), 10))
        assert frame["type"] == "pending_dequeue"
        assert frame["ops"][0]["op_id"] == op_id
        assert frame["ops"][0]["requires_confirmation"] is True  # mutável parkada

        # ack executing → executa → tool_result
        await ws.send(
            json.dumps(
                {
                    "protocol_version": 1,
                    "type": "pending_ack",
                    "msg_id": "pa",
                    "ts": "t",
                    "op_id": op_id,
                    "decision": "executing",
                }
            )
        )
        call = frame["ops"][0]["call"]
        await ws.send(
            json.dumps(
                {
                    "protocol_version": 1,
                    "type": "tool_result",
                    "msg_id": "tr",
                    "ts": "t",
                    "call_id": call["call_id"],
                    "ok": True,
                    "result": {"exit_code": 0, "stdout": "arquivo.txt"},
                }
            )
        )
        await asyncio.sleep(0.5)
        conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
        conn.row_factory = sqlite3.Row
        done = conn.execute(
            "SELECT status, result FROM pending_ops WHERE op_id = ?", (op_id,)
        ).fetchone()
        conn.close()
        assert done is not None and done["status"] == "executed"
        assert "exit_code" in (done["result"] or "")
        await ws.close()
    finally:
        await _stop_gateway(gw)
