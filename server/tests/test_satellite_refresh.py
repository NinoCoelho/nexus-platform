# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tier B: short access + rotating refresh for the satellite (real gateway)."""

from __future__ import annotations

import datetime as _dt
import sqlite3
from pathlib import Path

import pytest
from test_e2e_bloco_a import _master_token
from test_satellite_onboarding import _device_row, _hello
from test_smoke_two_users import _start_gateway, _stop_gateway


def _set(gw, device_id: str, **cols) -> None:
    conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
    sets = ", ".join(f"{k} = ?" for k in cols)
    conn.execute(f"UPDATE devices SET {sets} WHERE device_id = ?", (*cols.values(), device_id))
    conn.commit()
    conn.close()


def _ago(seconds: int) -> str:
    return (_dt.datetime.now(_dt.UTC) - _dt.timedelta(seconds=seconds)).isoformat()


async def _user(gw, master, email: str) -> str:
    async with gw.client(master) as m:
        plan = (await m.post("/admin/plans", json={"name": "sat-r", "quota_monthly_usd": 20.0})).json()
        inv = (
            await m.post(
                "/admin/invites", json={"email": email, "plan_id": plan["id"], "ttl_hours": 24}
            )
        ).json()
    async with gw.client() as anon:
        acc = await anon.post("/auth/accept", json={"token": inv["token"], "password": "pw-r"})
    return acc.json()["token"]


async def _pair(gw, user, *, refresh: bool) -> dict:
    tk = (await user.post("/ext/reauth", json={"password": "pw-r"})).json()["ticket"]
    inv = (await user.post("/api/satellite/pair-code", json={"ticket": tk})).json()
    body = {"code": inv["code"], "name": "srv"}
    if refresh:
        body["refresh"] = True
    r = await user.post("/satellite/pair", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def _refresh(gw, device_id: str, refresh_token: str):
    async with gw.client() as anon:
        return await anon.post(
            "/satellite/refresh", json={"device_id": device_id, "refresh_token": refresh_token}
        )


@pytest.mark.timeout(300)
async def test_refresh_flow_rotation_reuse_and_revocation(tmp_path: Path):
    gw = await _start_gateway(tmp_path, bridge_tools=["terminal"])
    try:
        master = await _master_token(gw)
        utok = await _user(gw, master, "refresh@corp.com")
        async with gw.client(utok) as user:
            # old client (without `refresh`): permanent token, no new fields
            old = await _pair(gw, user, refresh=False)
            assert "refresh_token" not in old
            assert _device_row(gw, old["device_id"])["access_expires_at"] is None

            p = await _pair(gw, user, refresh=True)
            row = _device_row(gw, p["device_id"])
            assert p["expires_in"] > 0 and row["access_expires_at"] and row["refresh_hash"]
            assert p["refresh_token"] not in (row["refresh_hash"] or "")  # only the hash in the database
            assert row["expires_at"] is None  # the pairing window does not apply

            # access is valid on the WS; expired => refused
            ack = await _hello(gw, p["device_token"], p["device_id"])
            assert ack["type"] == "hello_ack"
            _set(gw, p["device_id"], access_expires_at=_ago(5))
            with pytest.raises(Exception):  # noqa: B017 — handshake recusado (4401)
                await _hello(gw, p["device_token"], p["device_id"])

            # refresh swaps the pair; the new access is valid again
            r1 = await _refresh(gw, p["device_id"], p["refresh_token"])
            assert r1.status_code == 200, r1.text
            n1 = r1.json()
            assert n1["device_token"] != p["device_token"] and n1["refresh_token"] != p["refresh_token"]
            assert (await _hello(gw, n1["device_token"], p["device_id"]))["type"] == "hello_ack"

            # the old access does not come back to life
            with pytest.raises(Exception):  # noqa: B017
                await _hello(gw, p["device_token"], p["device_id"])

            # previous one within the grace period (lost response) => new pair, no revocation
            r2 = await _refresh(gw, p["device_id"], p["refresh_token"])
            assert r2.status_code == 200, r2.text
            n2 = r2.json()

            # reuse of the previous one (n1) OUTSIDE the grace period => revokes the whole device
            _set(gw, p["device_id"], refresh_rotated_at=_ago(3600))
            bad = await _refresh(gw, p["device_id"], n1["refresh_token"])
            assert bad.status_code == 401
            assert _device_row(gw, p["device_id"])["revoked_at"]
            # and the most recent legitimate refresh dies too (compromised family)
            assert (await _refresh(gw, p["device_id"], n2["refresh_token"])).status_code == 401
            with pytest.raises(Exception):  # noqa: B017
                await _hello(gw, n2["device_token"], p["device_id"])

            # refresh inventado / device inexistente: mesmo 401 uniforme
            assert (await _refresh(gw, "dev-nope", "x")).status_code == 401
            assert (await _refresh(gw, old["device_id"], "x")).status_code == 401

            # refresh expirado
            q = await _pair(gw, user, refresh=True)
            _set(gw, q["device_id"], refresh_expires_at=_ago(5))
            assert (await _refresh(gw, q["device_id"], q["refresh_token"])).status_code == 401

            # revocation by the owner: refresh stops working
            s = await _pair(gw, user, refresh=True)
            assert (await user.delete(f"/api/satellite/devices/{s['device_id']}")).json() == {"revoked": True}
            assert (await _refresh(gw, s["device_id"], s["refresh_token"])).status_code == 401
    finally:
        await _stop_gateway(gw)
