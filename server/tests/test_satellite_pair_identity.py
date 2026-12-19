# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Phase 4: identity chosen at invite time (alias/tags/default) + hello profile in the list."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import websockets
from test_e2e_bloco_a import _master_token
from test_satellite_refresh import _pair as _pair_plain  # noqa: F401  (mesmo fluxo base)
from test_satellite_refresh import _user
from test_smoke_two_users import _start_gateway, _stop_gateway


async def _invite(user, **extra) -> object:
    tk = (await user.post("/ext/reauth", json={"password": "pw-r"})).json()["ticket"]
    return await user.post("/api/satellite/pair-code", json={"ticket": tk, **extra})


async def _pair(user, **extra) -> dict:
    inv = await _invite(user, **extra)
    assert inv.status_code == 200, inv.text
    r = await user.post(
        "/satellite/pair", json={"code": inv.json()["code"], "name": "Mac do Nino", "refresh": True}
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _hello(gw, token: str, device_id: str, mode: dict) -> None:
    ws = await websockets.connect(f"ws://127.0.0.1:{gw.port}/relay/ws?token={token}")
    try:
        await ws.send(json.dumps({
            "protocol_version": 1, "type": "hello", "msg_id": "h", "ts": "t",
            "device_id": device_id, "app_version": "0.1.0", "os": "linux",
            "hostname": "srv1", "mode": mode,
        }))
        await asyncio.wait_for(ws.recv(), 10)
    finally:
        await ws.close()


@pytest.mark.timeout(300)
async def test_invite_identity_default_rules_and_profile(tmp_path: Path):
    gw = await _start_gateway(tmp_path, bridge_tools=["terminal"])
    try:
        master = await _master_token(gw)
        utok = await _user(gw, master, "ident@corp.com")
        async with gw.client(utok) as user:
            # reserved alias / empty slug: fails early, in the web
            assert (await _invite(user, alias="server")).status_code == 400

            a = await _pair(user, alias="Servidor Prod", tags=["prod", "linux"])
            await _hello(gw, a["device_token"], a["device_id"], {"profile": "autonomous", "unattended": True})
            devs = {d["device_id"]: d for d in (await user.get("/api/satellite/devices")).json()}
            da = devs[a["device_id"]]
            assert da["alias"] == "servidor-prod" and da["tags"] == ["linux", "prod"]
            assert da["default"] is True  # the first becomes the default
            assert da["profile"] == "autonomous"
            assert da["refresh_expires_at"]  # the UI warns when it needs to pair again

            # alias already in use: 409 at invite time (not in the app, minutes later)
            assert (await _invite(user, alias="servidor prod")).status_code == 409

            # the second does not steal the default, unless it asks
            b = await _pair(user, alias="laptop")
            await _hello(gw, b["device_token"], b["device_id"], {})
            devs = {d["device_id"]: d for d in (await user.get("/api/satellite/devices")).json()}
            assert devs[b["device_id"]]["default"] is False and devs[a["device_id"]]["default"] is True
            assert devs[b["device_id"]]["profile"] == "interactive"  # hello antigo: deduzido

            c = await _pair(user, alias="nas", make_default=True)
            await _hello(gw, c["device_token"], c["device_id"], {"profile": "observer", "read_only": True})
            devs = {d["device_id"]: d for d in (await user.get("/api/satellite/devices")).json()}
            assert [k for k, d in devs.items() if d["default"]] == [c["device_id"]]
            assert devs[c["device_id"]]["profile"] == "observer"

            # whoami returns the alias for the app to show
            async with gw.client() as anon:
                w = await anon.get("/relay/whoami", headers={"authorization": f"Bearer {c['device_token']}"})
            assert w.json()["alias"] == "nas"
    finally:
        await _stop_gateway(gw)
