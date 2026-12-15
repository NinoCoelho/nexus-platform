"""E2E §14.1 — card de onboarding do satélite: mint → hello fake → conectado.

Gateway real: o card consulta /api/satellite/onboarding (eligible × connected),
mint em /api/satellite/pair cria device do PRÓPRIO usuário com token de
janela curta (hash no banco, token na resposta uma única vez), o primeiro
hello do satélite consome a janela e `connected` vira true — o card fecha.
Plano sem can_satellite: sem card (negação limpa, mint 403).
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


async def _hello(gw, token: str, device_id: str, *, close: bool = True):
    """Handshake hello → hello_ack. ``close=False`` mantém o satélite
    conectado (connected=True exige socket vivo)."""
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
            # 1. elegível, ainda não conectado
            status = (await user.get("/api/satellite/onboarding")).json()
            assert status == {"eligible": True, "connected": False}

            # 2. mint: token sai uma vez, banco guarda só hash + janela
            pair = (await user.post("/api/satellite/pair")).json()
            assert pair["deep_link"].startswith("nexusplatform://pair?")
            assert "gateway=" in pair["deep_link"] and f"token={pair['token']}" in pair["deep_link"]
            row = _device_row(gw, pair["device_id"])
            assert row and row["user_id"] == uid
            assert row["token_hash"] != pair["token"]  # hash, nunca o valor
            assert pair["token"] not in (row["token_hash"] or "")
            assert row["expires_at"] is not None  # janela curta de pareamento

            # 3. hello do satélite fake ⇒ consome a janela e conecta
            result = await _hello(gw, pair["token"], pair["device_id"], close=False)
            ack, ws = result
            assert ack["type"] == "hello_ack"
            try:
                # 4. o card fecha sozinho: connected=true (socket vivo)
                status = (await user.get("/api/satellite/onboarding")).json()
                assert status["connected"] is True
                # 4b. Configurações → Dispositivos: lista do PRÓPRIO usuário, revogável
                devs = (await user.get("/api/satellite/devices")).json()
                assert [d["device_id"] for d in devs] == [pair["device_id"]]
                assert devs[0]["connected"] is True and devs[0]["last_seen"]
                async with gw.client(master) as m:  # outro usuário não revoga
                    assert (await m.delete(f"/api/satellite/devices/{pair['device_id']}")).status_code == 404
                assert (await user.delete(f"/api/satellite/devices/{pair['device_id']}")).json() == {"revoked": True}
                assert (await user.get("/api/satellite/devices")).json() == []
                assert (await user.get("/api/satellite/onboarding")).json()["connected"] is False
            finally:
                await ws.close()
            assert _device_row(gw, pair["device_id"])["expires_at"] is None

        # 5. master também vê (mesmo usuário, múltiplos leitores ok)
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
            assert status == {"eligible": False, "connected": False}
            denied = await user.post("/api/satellite/pair")
            assert denied.status_code == 403  # negação limpa: sem card, sem token
    finally:
        await _stop_gateway(gw)


@pytest.mark.timeout(300)
async def test_pairing_window_rejects_expired_token(tmp_path: Path):
    """Token de pareamento fora da janela (sem hello) não autentica."""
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
            pair = (await user.post("/api/satellite/pair")).json()

        # Simula a janela expirada sem o satélite ter conectado.
        conn = sqlite3.connect(str(gw.data_dir / "platform.db"))
        conn.execute(
            "UPDATE devices SET expires_at = '2020-01-01T00:00:00+00:00' WHERE device_id = ?",
            (pair["device_id"],),
        )
        conn.commit()
        conn.close()

        with pytest.raises(Exception):
            await _hello(gw, pair["token"], pair["device_id"])

        # E o token NÃO vira credential: o relo continua expirado.
        row = _device_row(gw, pair["device_id"])
        assert row["expires_at"] == "2020-01-01T00:00:00+00:00"
        assert uid
    finally:
        await _stop_gateway(gw)
