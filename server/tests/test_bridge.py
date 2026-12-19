# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Phase 2a — bridge: handshake, worker→satellite dispatch, device tokens.

REAL gateway served by in-process uvicorn; fake satellite = client
`websockets` connecting to /relay/ws. No real nexus worker here (the worker's
proxy stub is exercised by the phase 1 smoke diagnostics; the E2E
with the Tauri satellite is slice 2c).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
import websockets

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.security import sha256_hex

DEV_TOKEN = "devtok-abc123"


async def _serve(tmp_path: Path, **cfg):
    app = create_app(make_config(tmp_path / "platform", sweep_secs=9999, **cfg))
    server_cfg = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(server_cfg)
    asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    return app, server, int(port)


async def _stop(server) -> None:
    server.should_exit = True
    await asyncio.sleep(0.1)


def _setup_user_and_device(app, device_token: str = DEV_TOKEN) -> tuple[str, str]:
    auth = app.state.platform.auth
    user = auth.create_user("u@x.com", "pw123456", role="user", plan_id=None)
    uid = str(user["id"])
    app.state.platform.store.create_device(
        "dev-1", uid, "notebook", "satellite", sha256_hex(device_token)
    )
    # fake instance token in the supervisor (no real nexus worker in this test)
    sup = app.state.platform.supervisor
    sup._workers[uid] = SimpleNamespace(
        token="inst-tok", user_id=uid, proc=SimpleNamespace(poll=lambda: None)
    )
    return uid, "inst-tok"


async def test_device_offline_and_instance_auth(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _setup_user_and_device(app)
        base = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            # without an instance token ⇒ 401 (never trusts X-User-Id)
            r = await client.post(
                "/internal/bridge/dispatch",
                json={"tool": "terminal", "args": {}},
                headers={"X-User-Id": "someone"},
            )
            assert r.status_code == 401
            # satellite offline ⇒ device_offline (409), never 429
            r = await client.post(
                "/internal/bridge/dispatch",
                headers={"Authorization": "Bearer inst-tok"},
                json={"tool": "terminal", "args": {"command": "ls"}},
            )
            assert r.status_code == 409
            assert r.json()["error"]["code"] == "device_offline"
    finally:
        await _stop(server)


async def test_handshake_dispatch_and_revoke(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _setup_user_and_device(app)
        base = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
            await ws.send(
                json.dumps(
                    {
                        "protocol_version": 1,
                        "type": "hello",
                        "msg_id": "m0",
                        "ts": "t",
                        "device_id": "dev-1",
                        "app_version": "0.1.0",
                        "os": "mac",
                    }
                )
            )
            ack = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert ack["type"] == "hello_ack"
            assert 1 in ack["supported_protocol_versions"]
            cat = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert cat["type"] == "catalog" and cat["tools"] == []

            # dispatch → tool_call on the satellite → tool_result back
            post_task = asyncio.create_task(
                client.post(
                    "/internal/bridge/dispatch",
                    headers={"Authorization": "Bearer inst-tok"},
                    json={"tool": "terminal", "args": {"command": "ls"}, "timeout_ms": 10000},
                )
            )
            call = json.loads(await asyncio.wait_for(ws.recv(), 10))
            assert call["type"] == "tool_call"
            assert call["protocol_version"] == 1
            assert call["tool"] == "terminal" and call["mutable"] is True
            await ws.send(
                json.dumps(
                    {
                        "protocol_version": 1,
                        "type": "tool_result",
                        "msg_id": "m1",
                        "ts": "t",
                        "call_id": call["call_id"],
                        "ok": True,
                        "result": {"exit_code": 0, "stdout": "file.txt"},
                    }
                )
            )
            resp = await post_task
            assert resp.status_code == 200
            body = resp.json()
            assert body["ok"] is True and body["result"]["stdout"] == "file.txt"

            # wrong major ⇒ protocol_mismatch, loud failure
            await ws.send(
                json.dumps({"protocol_version": 99, "type": "ping", "msg_id": "m2", "ts": "t"})
            )
            err = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert err["type"] == "error" and err["code"] == "protocol_mismatch"

            await ws.close()

            # revoked device ⇒ new connection refused
            app.state.platform.store.revoke_device("dev-1")
            with pytest.raises(Exception):
                ws2 = await asyncio.wait_for(
                    websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}"), 5
                )
                await asyncio.wait_for(ws2.recv(), 5)
    finally:
        await _stop(server)


async def test_admin_mint_token_connects(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        auth = app.state.platform.auth
        auth.create_user("m@x.com", "pw123456", role="master", plan_id=None)
        login = auth.login("m@x.com", "pw123456")
        base = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            mint = await client.post(
                "/admin/devices",
                headers={"Authorization": f"Bearer {login['token']}"},
                json={"name": "meu notebook", "kind": "satellite"},
            )
            assert mint.status_code == 200
            token = mint.json()["token"]
            assert mint.json()["device_id"].startswith("dev-")
            # minted token actually connects
            ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={token}")
            await ws.send(
                json.dumps({"protocol_version": 1, "type": "ping", "msg_id": "m", "ts": "t"})
            )
            pong = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert pong["type"] == "pong"
            await ws.close()
            # invalid token ⇒ handshake refused
            with pytest.raises(Exception):
                ws_bad = await asyncio.wait_for(
                    websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token=lixo"), 5
                )
                await asyncio.wait_for(ws_bad.recv(), 5)
    finally:
        await _stop(server)


async def test_catalog_reflects_bridge_tools(tmp_path: Path):
    app, server, port = await _serve(tmp_path, bridge_tools=["terminal", "page"])
    try:
        _setup_user_and_device(app)
        ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
        await ws.send(
            json.dumps({"protocol_version": 1, "type": "hello", "msg_id": "m", "ts": "t"})
        )
        await asyncio.wait_for(ws.recv(), 5)  # hello_ack
        cat = json.loads(await asyncio.wait_for(ws.recv(), 5))
        names = {t["name"] for t in cat["tools"]}
        assert names == {"terminal", "page"}
        mut = {t["name"]: t["mutable"] for t in cat["tools"]}
        assert mut["terminal"] is True and mut["page"] is False
        await ws.close()
    finally:
        await _stop(server)
