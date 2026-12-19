# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""E2E §14.1 — satellite onboarding card: mint → fake hello → connected.

Real gateway: the card queries /api/satellite/onboarding (eligible × connected),
mint at /api/satellite/pair creates a device for the user THEMSELVES with a short-window
token (hash in the DB, token in the response only once), the satellite's first
hello consumes the window and `connected` becomes true — the card closes.
Plan without can_satellite: no card (clean denial, mint 403).
"""

from __future__ import annotations

import json
import sqlite3

import pytest
import websockets

from test_e2e_bloco_a import _master_token, _uid_of
from test_smoke_two_users import _start_gateway, _stop_gateway


def _device_row(gw, device_id: str) -> dict:
    conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM devices WHERE device_id = ?", (device_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else {}


async def _mint(user, password: str) -> dict:
    """Product flow: confirmed password → code → exchange for the device token."""
    tk = (await user.post("/ext/reauth", json={"password": password})).json()["ticket"]
    inv = (await user.post("/api/satellite/pair-code", json={"ticket": tk})).json()
    r = await user.post("/satellite/pair", json={"code": inv["code"], "name": "meu mac"})
    assert r.status_code == 200, r.text
    d = r.json()
    return {"device_id": d["device_id"], "token": d["device_token"], "invite": inv}


async def _hello(gw, token: str, device_id: str, *, close: bool = True):
    """Handshake hello → hello_ack. ``close=False`` keeps the satellite
    connected (connected=True requires a live socket)."""
    import asyncio

    ws = await websockets.connect(f"ws://127.0.0.1:{gw.port}/relay/ws?token={token}")
    try:
        await ws.send(
            json.dumps(
                {
                    "protocol_version": 1,
                    "type": "hello",
                    "msg_id": "h",
                    "ts": "t",
                    "device_id": device_id,
                    "app_version": "0.1.0",
                    "os": "mac",
                }
            )
        )
        ack = json.loads(await asyncio.wait_for(ws.recv(), 10))
        if close:
            await ws.close()
            return ack
        return ack, ws
    except Exception:
        await ws.close()
        raise


@pytest.mark.timeout(300)
async def test_onboarding_pair_and_hello(tmp_path: Path):
    gw = await _start_gateway(tmp_path, bridge_tools=["terminal"])
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            plan = (
                await m.post(
                    "/admin/plans",
                    json={"name": "sat3", "quota_monthly_usd": 20.0},
                )
            ).json()
            inv = (
                await m.post(
                    "/admin/invites",
                    json={"email": "onboard@corp.com", "plan_id": plan["id"], "ttl_hours": 24},
                )
            ).json()
        async with gw.client() as anon:
            acc = await anon.post(
                "/auth/accept", json={"token": inv["token"], "password": "pw-on"}
            )
        user_token = acc.json()["token"]
        uid = await _uid_of(gw, master, "onboard@corp.com")
        assert uid

        async with gw.client(user_token) as user:
            # 1. eligible, not yet connected
            status = (await user.get("/api/satellite/onboarding")).json()
            assert status == {"eligible": True, "connected": False, "connected_count": 0}

            # 2. mint: the token comes out once, the DB keeps only hash + window
            pair = await _mint(user, "pw-on")
            link = pair["invite"]["deep_link"]
            assert link.startswith("nexusplatform://pair?")
            assert "server=" in link and "code=" in link
            assert pair["token"] not in link  # the permanent token never goes in a URL
            row = _device_row(gw, pair["device_id"])
            assert row and row["user_id"] == uid
            assert row["token_hash"] != pair["token"]  # hash, never the value
            assert pair["token"] not in (row["token_hash"] or "")
            assert row["expires_at"] is not None  # short pairing window

            # 3. fake satellite hello ⇒ consumes the window and connects
            result = await _hello(gw, pair["token"], pair["device_id"], close=False)
            ack, ws = result
            assert ack["type"] == "hello_ack"
            try:
                # 4. the card closes by itself: connected=true (live socket)
                status = (await user.get("/api/satellite/onboarding")).json()
                assert status["connected"] is True
                # 4b. Settings → Devices: the user's OWN list, revocable
                devs = (await user.get("/api/satellite/devices")).json()
                assert [d["device_id"] for d in devs] == [pair["device_id"]]
                assert devs[0]["connected"] is True and devs[0]["last_seen"]
                async with gw.client(master) as m:  # another user does not revoke
                    assert (await m.delete(f"/api/satellite/devices/{pair['device_id']}")).status_code == 404
                assert (await user.delete(f"/api/satellite/devices/{pair['device_id']}")).json() == {"revoked": True}
                assert (await user.get("/api/satellite/devices")).json() == []
                assert (await user.get("/api/satellite/onboarding")).json()["connected"] is False
            finally:
                await ws.close()
            assert _device_row(gw, pair["device_id"])["expires_at"] is None

        # 5. master also sees it (same user, multiple readers ok)
        async with gw.client(master) as m:
            assert (await m.get("/api/satellite/onboarding")).json()["eligible"] is True
    finally:
        await _stop_gateway(gw)


@pytest.mark.timeout(300)
async def test_onboarding_denied_without_plan_flag(tmp_path: Path):
    gw = await _start_gateway(tmp_path, bridge_tools=["terminal"])
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            plan = (
                await m.post(
                    "/admin/plans",
                    json={
                        "name": "nosat3",
                        "quota_monthly_usd": 20.0,
                        "flags": {"can_satellite": False},
                    },
                )
            ).json()
            inv = (
                await m.post(
                    "/admin/invites",
                    json={"email": "nosat@corp.com", "plan_id": plan["id"], "ttl_hours": 24},
                )
            ).json()
        async with gw.client() as anon:
            acc = await anon.post(
                "/auth/accept", json={"token": inv["token"], "password": "pw-ns"}
            )
        user_token = acc.json()["token"]

        async with gw.client(user_token) as user:
            status = (await user.get("/api/satellite/onboarding")).json()
            assert status == {"eligible": False, "connected": False, "connected_count": 0}
            tk = (await user.post("/ext/reauth", json={"password": "pw-ns"})).json()["ticket"]
            denied = await user.post("/api/satellite/pair-code", json={"ticket": tk})
            assert denied.status_code == 403  # clean denial: no card, no token
    finally:
        await _stop_gateway(gw)


@pytest.mark.timeout(300)
async def test_pairing_window_rejects_expired_token(tmp_path: Path):
    """Pairing token outside the window (without hello) does not authenticate."""
    gw = await _start_gateway(tmp_path, bridge_tools=["terminal"])
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            plan = (
                await m.post(
                    "/admin/plans",
                    json={"name": "sat4", "quota_monthly_usd": 20.0},
                )
            ).json()
            inv = (
                await m.post(
                    "/admin/invites",
                    json={"email": "late@corp.com", "plan_id": plan["id"], "ttl_hours": 24},
                )
            ).json()
        async with gw.client() as anon:
            acc = await anon.post(
                "/auth/accept", json={"token": inv["token"], "password": "pw-late"}
            )
        user_token = acc.json()["token"]
        uid = await _uid_of(gw, master, "late@corp.com")

        async with gw.client(user_token) as user:
            pair = await _mint(user, "pw-late")

        # Simulates the expired window without the satellite having connected.
        conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
        conn.execute(
            "UPDATE devices SET expires_at = '2020-01-01T00:00:00+00:00' WHERE device_id = ?",
            (pair["device_id"],),
        )
        conn.commit()
        conn.close()

        with pytest.raises(Exception):
            await _hello(gw, pair["token"], pair["device_id"])

        # And the token does NOT become a credential: the window stays expired.
        row = _device_row(gw, pair["device_id"])
        assert row["expires_at"] == "2020-01-01T00:00:00+00:00"
        assert uid
    finally:
        await _stop_gateway(gw)


@pytest.mark.timeout(300)
async def test_pair_code_needs_password_and_is_single_use(tmp_path: Path):
    """Without a confirmed password there is no invite; the code works once; uniform error."""
    gw = await _start_gateway(tmp_path, bridge_tools=["terminal"])
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            plan = (await m.post("/admin/plans", json={"name": "sat5", "quota_monthly_usd": 20.0})).json()
            inv = (await m.post("/admin/invites", json={"email": "once@corp.com", "plan_id": plan["id"], "ttl_hours": 24})).json()
        async with gw.client() as anon:
            user_token = (await anon.post("/auth/accept", json={"token": inv["token"], "password": "pw-once"})).json()["token"]
        async with gw.client(user_token) as user:
            # no ticket / fake ticket: refused
            assert (await user.post("/api/satellite/pair-code", json={"ticket": ""})).status_code in (400, 401, 403)
            assert (await user.post("/api/satellite/pair-code", json={"ticket": "fake"})).status_code in (400, 401, 403)
            # the old endpoint, which gave the token with the session alone, no longer exists
            assert (await user.post("/api/satellite/pair")).status_code in (404, 405)
            pair = await _mint(user, "pw-once")
        async with gw.client() as anon:
            again = await anon.post("/satellite/pair", json={"code": pair["invite"]["code"]})
            wrong = await anon.post("/satellite/pair", json={"code": "ZZZZ-ZZZZ"})
        assert again.status_code == 400 and wrong.status_code == 400  # single use + uniform error
        assert again.json() == wrong.json()
    finally:
        await _stop_gateway(gw)


async def test_invite_status_new_device_closes_not_reconnect(tmp_path: Path):
    """§Add machine: the dialog polls the INVITE, not the general connected state.

    With a device already connected, generating a new invite must not close the card:
    status stays 'active' until THIS invite is consumed by a new device.
    """
    gw = await _start_gateway(tmp_path, bridge_tools=["terminal"])
    try:
        master = await _master_token(gw)
        async with gw.client(master) as m:
            plan = (
                await m.post(
                    "/admin/plans", json={"name": "sat9", "quota_monthly_usd": 20.0}
                )
            ).json()
            inv = (
                await m.post(
                    "/admin/invites",
                    json={"email": "addmach@corp.com", "plan_id": plan["id"], "ttl_hours": 24},
                )
            ).json()
        async with gw.client() as anon:
            acc = await anon.post(
                "/auth/accept", json={"token": inv["token"], "password": "pw-am"}
            )
        async with gw.client(acc.json()["token"]) as user:
            # 1) first satellite connected (the user's "Mac")
            first = await _mint(user, "pw-am")
            _ack, _ws = await _hello(gw, first["token"], first["device_id"], close=False)

            # 2) invite for the SECOND machine: stays active even with connected=true
            tk = (await user.post("/ext/reauth", json={"password": "pw-am"})).json()["ticket"]
            inv2 = (
                await user.post("/api/satellite/pair-code", json={"ticket": tk, "alias": "a1"})
            ).json()
            assert inv2.get("invite_id"), inv2
            st = (await user.get(f"/api/satellite/invites/{inv2['invite_id']}")).json()
            assert st["status"] == "active", st

            # 3) second device consumes THIS invite → consumed + right device
            r = await user.post("/satellite/pair", json={"code": inv2["code"], "name": "srv a1"})
            assert r.status_code == 200, r.text
            dev2 = r.json()["device_id"]
            st = (await user.get(f"/api/satellite/invites/{inv2['invite_id']}")).json()
            assert st["status"] == "consumed", st
            assert st["device_id"] == dev2, st
            assert st.get("device_alias") == "a1", st
        await _ws.close()
    finally:
        await _stop_gateway(gw)
