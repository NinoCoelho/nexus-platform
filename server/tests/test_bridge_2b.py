# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Phase 2b — pendings (park/dequeue/ack/expiry), cancel and tickets."""

from __future__ import annotations

import asyncio
import datetime as _dt
import json

import httpx
import websockets

from test_bridge import _serve, _stop, DEV_TOKEN


def _store(app):
    return app.state.platform.store


async def test_park_dequeue_ack_execute(tmp_path):
    app, server, port = await _serve(tmp_path)
    try:
        from test_bridge import _setup_user_and_device

        _setup_user_and_device(app)
        base = f"http://127.0.0.1:{port}"
        headers = {"Authorization": "Bearer inst-tok"}
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            # satellite offline ⇒ park + 409 with op_id
            r = await client.post(
                "/internal/bridge/dispatch",
                headers=headers,
                json={"tool": "terminal", "args": {"command": "backup.sh"}, "timeout_ms": 10000},
            )
            assert r.status_code == 409
            op_id = r.json()["error"]["op_id"]
            assert op_id
            assert _store(app).get_pending_op(op_id)["status"] == "queued"

            # connect ⇒ automatic pending_dequeue; parked mutating ⇒ confirmation
            ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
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
            assert json.loads(await asyncio.wait_for(ws.recv(), 5))["type"] == "hello_ack"
            frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert frame["type"] == "pending_dequeue"
            op = frame["ops"][0]
            assert op["op_id"] == op_id
            assert op["requires_confirmation"] is True  # mutating parked offline
            assert op["call"]["tool"] == "terminal"

            # ack executing ⇒ delivered; satellite execution ⇒ tool_result executed
            await ws.send(
                json.dumps(
                    {
                        "protocol_version": 1,
                        "type": "pending_ack",
                        "msg_id": "a1",
                        "ts": "t",
                        "op_id": op_id,
                        "decision": "executing",
                    }
                )
            )
            call_id = op["call"]["call_id"]
            await ws.send(
                json.dumps(
                    {
                        "protocol_version": 1,
                        "type": "tool_result",
                        "msg_id": "a2",
                        "ts": "t",
                        "call_id": call_id,
                        "ok": True,
                        "result": {"exit_code": 0},
                    }
                )
            )
            await asyncio.sleep(0.3)
            assert _store(app).get_pending_op(op_id)["status"] == "executed"
            assert "exit_code" in (_store(app).get_pending_op(op_id)["result"] or "")
            await ws.close()

            # parked read-only ⇒ dequeue WITHOUT confirmation
            r = await client.post(
                "/internal/bridge/dispatch",
                headers=headers,
                json={"tool": "delegate_status", "args": {}},  # `page` now goes to the Chrome extension
            )
            assert r.status_code == 409
            ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
            await ws.send(
                json.dumps({"protocol_version": 1, "type": "hello", "msg_id": "h", "ts": "t"})
            )
            assert json.loads(await asyncio.wait_for(ws.recv(), 5))["type"] == "hello_ack"
            frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert frame["type"] == "pending_dequeue"
            assert frame["ops"][0]["requires_confirmation"] is False
            await ws.close()
    finally:
        await _stop(server)


async def test_pending_expiry(tmp_path):
    app, server, port = await _serve(tmp_path)
    try:
        from test_bridge import _setup_user_and_device

        uid, _ = _setup_user_and_device(app)
        old = (_dt.datetime.now(_dt.UTC) - _dt.timedelta(hours=25)).isoformat()
        _store(app).insert_pending_op(
            op_id="op-old",
            user_id=uid,
            device_id="dev-1",
            call_json=json.dumps({"call_id": "c1", "tool": "terminal"}),
            tool="terminal",
            mutable=True,
            parked_at=old,
        )
        hub = app.state.platform.relay_hub
        delivered = hub.dequeue_for_user("dev-1", uid)
        assert delivered == []
        assert _store(app).get_pending_op("op-old")["status"] == "expired"
    finally:
        await _stop(server)


async def test_cancel_in_flight(tmp_path):
    app, server, port = await _serve(tmp_path)
    try:
        from test_bridge import _setup_user_and_device

        _setup_user_and_device(app)
        base = f"http://127.0.0.1:{port}"
        headers = {"Authorization": "Bearer inst-tok"}
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
            await ws.send(
                json.dumps({"protocol_version": 1, "type": "ping", "msg_id": "m", "ts": "t"})
            )
            await asyncio.wait_for(ws.recv(), 5)  # pong

            post_task = asyncio.create_task(
                client.post(
                    "/internal/bridge/dispatch",
                    headers=headers,
                    json={
                        "tool": "terminal",
                        "args": {"command": "sleep 999"},
                        "timeout_ms": 30000,
                    },
                )
            )
            call = json.loads(await asyncio.wait_for(ws.recv(), 10))
            assert call["type"] == "tool_call"

            # Stop na UI ⇒ cancel ponta a ponta
            cancel = await client.post(
                "/internal/bridge/cancel",
                headers=headers,
                json={"call_id": call["call_id"]},
            )
            assert cancel.status_code == 200 and cancel.json()["routed"] is True

            cancel_frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert cancel_frame["type"] == "cancel"
            assert cancel_frame["call_id"] == call["call_id"]

            # satellite kills the process and replies cancelled
            await ws.send(
                json.dumps(
                    {
                        "protocol_version": 1,
                        "type": "tool_result",
                        "msg_id": "r",
                        "ts": "t",
                        "call_id": call["call_id"],
                        "ok": False,
                        "error": {"code": "cancelled", "message": "killed"},
                    }
                )
            )
            resp = await post_task
            assert resp.status_code == 200
            assert resp.json()["error"]["code"] == "cancelled"
            await ws.close()
    finally:
        await _stop(server)


async def test_credential_ticket_single_use(tmp_path):
    app, server, port = await _serve(tmp_path)
    try:
        from test_bridge import _setup_user_and_device
        from nexus_platform_server.security import fernet_for

        uid, _ = _setup_user_and_device(app)
        f = fernet_for(app.state.platform.auth._secret)
        _store(app).upsert_site_credential(
            cred_id="cred-1",
            user_id=uid,
            domain="portal.example.com",
            username="fulano",
            password_enc=f.encrypt(b"senha-secreta").decode("utf-8"),
        )
        base = f"http://127.0.0.1:{port}"
        headers = {"Authorization": "Bearer inst-tok"}
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
            await ws.send(
                json.dumps({"protocol_version": 1, "type": "ping", "msg_id": "m", "ts": "t"})
            )
            await asyncio.wait_for(ws.recv(), 5)

            post_task = asyncio.create_task(
                client.post(
                    "/internal/bridge/dispatch",
                    headers=headers,
                    json={
                        "tool": "site_credential_fill",
                        "args": {"site": "portal.example.com", "domain": "portal.example.com"},
                        "timeout_ms": 10000,
                    },
                )
            )
            call = json.loads(await asyncio.wait_for(ws.recv(), 10))
            assert call["type"] == "tool_call" and call["tool"] == "site_credential_fill"
            ticket_frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
            assert ticket_frame["type"] == "credential_ticket"
            assert ticket_frame["tool_call_id"] == call["call_id"]
            assert ticket_frame["domain"] == "portal.example.com"

            # correct redeem: single-use, returns the secret once
            r = await client.post(
                "/relay/credential/redeem",
                params={"token": DEV_TOKEN},
                json={
                    "ticket": ticket_frame["ticket"],
                    "call_id": call["call_id"],
                    "domain": "portal.example.com",
                },
            )
            assert r.status_code == 200
            assert r.json() == {"username": "fulano", "password": "senha-secreta"}

            # replay ⇒ 403
            r2 = await client.post(
                "/relay/credential/redeem",
                params={"token": DEV_TOKEN},
                json={
                    "ticket": ticket_frame["ticket"],
                    "call_id": call["call_id"],
                    "domain": "portal.example.com",
                },
            )
            assert r2.status_code == 403

            # divergent domain ⇒ 403
            ticket2 = app.state.platform.relay_hub.issue_ticket(
                "call-x", "other.com", uid
            )
            r3 = await client.post(
                "/relay/credential/redeem",
                params={"token": DEV_TOKEN},
                json={"ticket": ticket2, "call_id": "call-x", "domain": "other.com"},
            )
            assert r3.status_code == 403  # no credential registered for the domain

            # fecha a tool_call pendente
            await ws.send(
                json.dumps(
                    {
                        "protocol_version": 1,
                        "type": "tool_result",
                        "msg_id": "r",
                        "ts": "t",
                        "call_id": call["call_id"],
                        "ok": True,
                        "result": {"filled": True},
                    }
                )
            )
            await post_task
            await ws.close()
    finally:
        await _stop(server)
