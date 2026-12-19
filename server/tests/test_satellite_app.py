# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Satellite app (Tauri): /relay/version, /relay/whoami, download, min_app_version
in hello_ack, upgrade_required and routing of terminal_job to the satellite."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import websockets

from test_bridge import DEV_TOKEN, _serve, _setup_user_and_device, _stop


def _hello(app_version: str = "0.1.0") -> str:
    return json.dumps(
        {"protocol_version": 1, "type": "hello", "msg_id": "h", "ts": "t", "device_id": "dev-1",
         "app_version": app_version, "os": "macos", "capabilities": ["terminal"], "jobs": []}
    )


async def _recv(ws, kind: str):
    for _ in range(6):
        frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
        if frame["type"] == kind:
            return frame
    raise AssertionError(f"frame {kind} did not arrive")


async def test_version_whoami_and_download(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("NEXUS_PLATFORM_SATELLITE_MIN_VERSION", raising=False)
    app, server, port = await _serve(tmp_path, bridge_tools=["terminal"])
    try:
        _setup_user_and_device(app)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as c:
            v = (await c.get("/relay/version")).json()
            assert v["supported_protocol_versions"] == [1]
            assert v["min_app_version"] == "0.1.0"

            assert (await c.get("/relay/whoami")).status_code == 401
            assert (await c.get("/relay/whoami", headers={"Authorization": "Bearer nope"})).status_code == 401
            w = await c.get("/relay/whoami", headers={"Authorization": f"Bearer {DEV_TOKEN}"})
            assert w.status_code == 200 and w.json()["device_id"] == "dev-1"
            assert w.json()["language"] is None  # account without a language = follow the system
            owner_id = app.state.platform.store.list_devices()[0]["user_id"]
            app.state.platform.store.set_user_language(owner_id, "es")
            w2 = await c.get("/relay/whoami", headers={"Authorization": f"Bearer {DEV_TOKEN}"})
            assert w2.json()["language"] == "es"
            # whoami neither consumes nor exposes the secret; revoked => 401
            app.state.platform.store.revoke_device("dev-1")
            assert (await c.get("/relay/whoami", headers={"Authorization": f"Bearer {DEV_TOKEN}"})).status_code == 401

            # download: empty => available=false; with a file => lists and serves; traversal => 404
            assert (await c.get("/api/satellite/download")).json()["available"] is False
            dist = app.state.platform.config.data_dir / "satellite-dist"
            dist.mkdir(parents=True)
            (dist / "Nexus-Satelite_0.2.0_aarch64.dmg").write_bytes(b"dmg-bytes")
            (dist / "segredo.txt").write_text("não listar")
            (dist / "nexus-satellite-0.2.0-linux-aarch64.tar.gz").write_bytes(b"tgz")
            lst = (await c.get("/api/satellite/download")).json()
            assert lst["available"] and lst["version"] == "0.2.0"
            assert {f["filename"]: f["platform"] for f in lst["files"]} == {
                "Nexus-Satelite_0.2.0_aarch64.dmg": "macos",
                "nexus-satellite-0.2.0-linux-aarch64.tar.gz": "linux",
                "install.sh": "linux",  # served from the checkout (repo), not from dist
            }
            r = await c.get("/download/satellite/Nexus-Satelite_0.2.0_aarch64.dmg")
            assert r.status_code == 200 and r.content == b"dmg-bytes" and r.headers["x-content-sha256"]
            assert (await c.get("/download/satellite/segredo.txt")).status_code == 404
            trav = await c.get("/download/satellite/..%2F..%2Fplatform.toml")
            assert "x-content-sha256" not in trav.headers  # not the download handler (falls to the fallback)
    finally:
        await _stop(server)


async def test_hello_ack_carries_min_app_version_and_old_app_gets_upgrade_required(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("NEXUS_PLATFORM_SATELLITE_MIN_VERSION", "0.5.0")
    app, server, port = await _serve(tmp_path, bridge_tools=["terminal"])
    try:
        _setup_user_and_device(app)
        ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
        await ws.send(_hello("0.1.0"))
        ack = await _recv(ws, "hello_ack")
        assert ack["min_app_version"] == "0.5.0"
        assert ack["supported_protocol_versions"] == [1]
        err = await _recv(ws, "error")
        assert err["code"] == "upgrade_required"
        await ws.close()

        ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
        await ws.send(_hello("0.5.0"))
        await _recv(ws, "hello_ack")
        cat = await _recv(ws, "catalog")  # no error in between: the version meets the minimum
        assert cat["type"] == "catalog"
        await ws.close()
    finally:
        await _stop(server)


async def test_terminal_job_goes_to_connected_satellite_and_tool_progress_is_accepted(tmp_path: Path):
    app, server, port = await _serve(tmp_path, bridge_tools=["terminal", "terminal_job"])
    try:
        _setup_user_and_device(app)
        headers = {"Authorization": "Bearer inst-tok"}
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as c:
            ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
            await ws.send(_hello())
            await _recv(ws, "catalog")

            async def satellite():
                call = await _recv(ws, "tool_call")
                assert call["tool"] == "terminal_job" and call["args"]["action"] == "list"
                await ws.send(json.dumps({"protocol_version": 1, "type": "tool_progress", "msg_id": "p", "ts": "t",
                                          "call_id": call["call_id"], "seq": 0, "heartbeat": True}))
                await ws.send(json.dumps({"protocol_version": 1, "type": "tool_result", "msg_id": "r", "ts": "t",
                                          "call_id": call["call_id"], "ok": True, "result": {"jobs": []}}))

            sat = asyncio.create_task(satellite())
            r = await c.post("/internal/bridge/dispatch", headers=headers,
                             json={"tool": "terminal_job", "args": {"action": "list"}})
            await sat
            assert r.status_code == 200, r.text
            res = r.json()["result"]
            # the gateway adds WHICH computer executed it (multi-satellite)
            assert res.pop("executed_on")["device_id"] == "dev-1" and res == {"jobs": []}
            await ws.close()
    finally:
        await _stop(server)


async def test_site_credentials_fill_issues_ticket_with_normalized_host(tmp_path: Path):
    app, server, port = await _serve(tmp_path, bridge_tools=["site_credentials"])
    try:
        _setup_user_and_device(app)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as c:
            ws = await websockets.connect(f"ws://127.0.0.1:{port}/relay/ws?token={DEV_TOKEN}")
            await ws.send(_hello())
            await _recv(ws, "catalog")

            async def satellite():
                call = await _recv(ws, "tool_call")
                ticket = await _recv(ws, "credential_ticket")
                assert ticket["tool_call_id"] == call["call_id"]
                assert ticket["domain"] == "github.com"  # normalized host, without scheme/path
                assert len(ticket["ticket"]) >= 32
                await ws.send(json.dumps({"protocol_version": 1, "type": "tool_result", "msg_id": "r", "ts": "t",
                                          "call_id": call["call_id"], "ok": True, "result": {"filled": ["password"]}}))

            sat = asyncio.create_task(satellite())
            r = await c.post("/internal/bridge/dispatch", headers={"Authorization": "Bearer inst-tok"},
                             json={"tool": "site_credentials",
                                   "args": {"action": "fill", "site": "https://GitHub.com/login"}})
            await sat
            assert r.status_code == 200 and r.json()["ok"] is True
            await ws.close()
    finally:
        await _stop(server)
