# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tier C: comandos assinados — chave no pareamento, endpoint autenticado, frames do hub."""

from __future__ import annotations

import base64
import json
import stat
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from test_e2e_bloco_a import _master_token
from test_satellite_pair_identity import _invite
from test_satellite_refresh import _user
from test_smoke_two_users import _start_gateway, _stop_gateway

from nexus_platform_server.signing import KEY_FILE, CommandSigner, signing_input


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _verify(pub: str, frame: dict, device_id: str) -> None:
    sig = frame["sig"]
    msg = signing_input(
        kid=sig["kid"], device_id=device_id, call_id=frame["call_id"], tool=frame["tool"],
        timeout_ms=frame["timeout_ms"], mutable=frame["mutable"], iat=sig["iat"], exp=sig["exp"],
        nonce=sig["nonce"], args_c=sig["args"],
    )
    Ed25519PublicKey.from_public_bytes(_unb64(pub)).verify(_unb64(sig["sig"]), msg)
    assert json.loads(sig["args"]) == frame["args"]


def test_signer_key_file_is_private_stable_and_signatures_bind_every_field(tmp_path: Path):
    s = CommandSigner(tmp_path)
    mode = stat.S_IMODE((tmp_path / KEY_FILE).stat().st_mode)
    assert mode == 0o600
    assert CommandSigner(tmp_path).public_key == s.public_key  # a chave sobrevive ao reinício
    args = {"command": "ls", "n": 1.5}
    sig = s.sign(device_id="d1", call_id="c1", tool="terminal", args=args, timeout_ms=1000, mutable=True, ttl_s=60)
    frame = {"call_id": "c1", "tool": "terminal", "timeout_ms": 1000, "mutable": True, "args": args, "sig": sig}
    _verify(s.public_key, frame, "d1")
    for tweak in (
        lambda f: f.update(tool="filesystem"), lambda f: f.update(call_id="c2"),
        lambda f: f.update(timeout_ms=2000), lambda f: f.update(mutable=False),
    ):
        f = dict(frame)
        tweak(f)
        with pytest.raises(Exception):  # noqa: B017 — InvalidSignature
            _verify(s.public_key, f, "d1")
    with pytest.raises(Exception):  # noqa: B017
        _verify(s.public_key, frame, "d2")  # outro dispositivo


@pytest.mark.timeout(300)
async def test_pair_returns_pin_and_endpoint_requires_device_token(tmp_path: Path):
    gw = await _start_gateway(tmp_path, bridge_tools=["terminal"])
    try:
        master = await _master_token(gw)
        utok = await _user(gw, master, "sign@corp.com")
        async with gw.client(utok) as user:
            inv = await _invite(user)
            r = await user.post("/satellite/pair", json={"code": inv.json()["code"], "name": "srv", "refresh": True})
            body = r.json()
            key = body["server_key"]
            assert key["alg"] == "ed25519" and len(key["kid"]) == 16
            signer = CommandSigner(gw.data_dir)  # mesma chave que o gateway gravou
            assert key["public_key"] == signer.public_key

            async with gw.client() as anon:
                assert (await anon.get("/satellite/server-key")).status_code == 401
                bad = await anon.get("/satellite/server-key", headers={"authorization": "Bearer nope"})
                assert bad.status_code == 401
                ok = await anon.get(
                    "/satellite/server-key", headers={"authorization": f"Bearer {body['device_token']}"}
                )
            assert ok.json() == key
    finally:
        await _stop_gateway(gw)


async def test_hub_signs_live_and_parked_frames_for_the_target_device(tmp_path: Path):
    from test_satellite_multi import _pair
    from test_terminal_sandbox import _serve, _user

    from nexus_platform_server.relay import BridgeOffline

    app, server, _ = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        hub = app.state.platform.relay_hub
        pub = hub.signer.public_key

        # offline: a op parada guarda o frame JÁ assinado (o banco de ops não ganha poder de forjar)
        _pair(app, uid, "dev-off", "Srv", online=False)
        with pytest.raises(BridgeOffline) as exc:
            await hub.dispatch(uid, "terminal", {"command": "df -h"}, 5000, device_id="dev-off")
        stored = app.state.platform.store.queued_pending_ops_for_device(uid, "dev-off")
        frame = json.loads(stored[0]["call"])
        assert frame["call_id"] == exc.value.op_id
        _verify(pub, frame, "dev-off")
        assert frame["sig"]["exp"] - frame["sig"]["iat"] > 23 * 3600  # cobre as 24 h de fila

        # entrega: o frame assinado segue intacto no pending_dequeue
        ops = hub.dequeue_for_user("dev-off", uid)
        _verify(pub, ops[0]["call"], "dev-off")

        # ao vivo: assinado para o device que recebeu
        _pair(app, uid, "dev-on", "Laptop", online=True)
        sent: list = []

        async def spy(ws, text):
            sent.append(json.loads(text))
            return await _fake_satellites_reply(hub, ws, text)

        async def _fake_satellites_reply(h, ws, text):
            data = json.loads(text)
            if data["type"] == "tool_call":
                h._pending[data["call_id"]].set_result({"ok": True, "call_id": data["call_id"], "result": {}})

        hub._send = spy  # type: ignore[method-assign]
        await hub.dispatch(uid, "terminal", {"command": "uptime"}, 5000, device_id="dev-on")
        live = next(f for f in sent if f["type"] == "tool_call")
        _verify(pub, live, "dev-on")
        with pytest.raises(Exception):  # noqa: B017 — assinatura de outro device não serve
            _verify(pub, live, "dev-off")
    finally:
        server.should_exit = True
