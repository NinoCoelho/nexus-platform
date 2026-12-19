# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Modo ausente: aprovação remota das confirmações do desktop (frames + REST)."""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path

import httpx
from test_terminal_sandbox import _serve

from nexus_platform_server.security import sha256_hex

PW = "pw123456"


class _WS:
    def __init__(self) -> None:
        self.frames: list[dict] = []

    async def send_text(self, text: str) -> None:
        self.frames.append(json.loads(text))

    def of(self, type_: str) -> list[dict]:
        return [f for f in self.frames if f["type"] == type_]


def _user(app, email: str, flags: dict | None = None) -> tuple[str, str]:
    p = app.state.platform
    plan_id = None
    if flags is not None:
        plan_id = f"p-{email}"
        p.store.create_plan(plan_id, plan_id, None, 100, 0, 0, "x", flags_json=json.dumps(flags))
    u = p.auth.create_user(email, PW, role="user", plan_id=plan_id)
    return str(u["id"]), p.auth.login(email, PW)["token"]


def _device(app, uid: str, device_id: str, *, online: bool = True) -> _WS:
    p = app.state.platform
    p.store.create_device(device_id, uid, "Mac", "satellite", sha256_hex(device_id))
    ws = _WS()
    if online:
        p.relay_hub.connect(device_id, uid, ws)  # type: ignore[arg-type]
    return ws


def _iso(secs: int) -> str:
    return (_dt.datetime.now(_dt.UTC) + _dt.timedelta(seconds=secs)).isoformat()


def _confirm(aid: str = "a1", **over) -> dict:
    return {
        "protocol_version": 1, "type": "confirm_remote", "id": aid, "call_id": "c1",
        "tool": "desktop_act", "summary": "Clicar em Enviar", "bot": {"id": "b", "name": "Bot"},
        "app": "Mail", "expires_at": _iso(120), "destructive": False, **over,
    }


async def _frame(hub, device_id: str, ws: _WS, frame: dict) -> None:
    await hub.handle_incoming(device_id, json.dumps({"protocol_version": 1, **frame}), ws)  # type: ignore[arg-type]


async def _away(hub, device_id, ws, active=True) -> None:
    await _frame(hub, device_id, ws, {"type": "away_state", "active": active, "until": _iso(3600), "apps": ["Mail"]})


def _client(port: int, token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", timeout=30, headers={"Authorization": f"Bearer {token}"}
    )


async def test_frames_create_and_close_approvals(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid, tok = _user(app, "a@x.com", {"can_desktop": True})
        ws = _device(app, uid, "dev-1")
        hub = app.state.platform.relay_hub
        await _frame(hub, "dev-1", ws, _confirm())  # não está ausente: ignorado
        async with _client(port, tok) as c:
            assert (await c.get("/api/satellite/approvals")).json()["pending"] == []
            await _away(hub, "dev-1", ws)
            await _frame(hub, "dev-1", ws, _confirm())
            await _frame(hub, "dev-1", ws, _confirm(summary="outro"))  # dedupe
            body = (await c.get("/api/satellite/approvals")).json()
            assert body["away"] == [{"device_id": "dev-1", "name": "Mac", "until": body["away"][0]["until"], "apps": ["Mail"]}]
            assert len(body["pending"]) == 1
            row = body["pending"][0]
            assert row["summary"] == "Clicar em Enviar" and row["bot"] == {"id": "b", "name": "Bot"}
            assert row["device_name"] == "Mac" and row["app"] == "Mail" and row["destructive"] is False
            await _frame(hub, "dev-1", ws, {"type": "confirm_remote_done", "id": "a1", "outcome": "local_approved"})
            body = (await c.get("/api/satellite/approvals")).json()
            assert body["pending"] == [] and body["recent"][0]["status"] == "local_approved"
    finally:
        server.should_exit = True


async def test_clipping_and_validation(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid, tok = _user(app, "a@x.com", {"can_desktop": True})
        ws = _device(app, uid, "dev-1")
        hub = app.state.platform.relay_hub
        await _away(hub, "dev-1", ws)
        await _frame(hub, "dev-1", ws, _confirm("bad id!"))
        await _frame(hub, "dev-1", ws, _confirm("x" * 65))
        await _frame(hub, "dev-1", ws, _confirm("t1", tool="terminal"))
        await _frame(hub, "dev-1", ws, _confirm("ok", summary="s" * 900, expires_at=_iso(3600)))
        async with _client(port, tok) as c:
            pend = (await c.get("/api/satellite/approvals")).json()["pending"]
        assert [p["id"] for p in pend] == ["ok"]
        assert len(pend[0]["summary"]) == 900  # a ação inteira, sem cortar o prefixo
        exp = _dt.datetime.fromisoformat(pend[0]["expires_at"])
        assert exp <= _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=5, seconds=2)
    finally:
        server.should_exit = True


async def test_approve_needs_password_deny_does_not(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid, tok = _user(app, "a@x.com", {"can_desktop": True})
        ws = _device(app, uid, "dev-1")
        hub = app.state.platform.relay_hub
        await _away(hub, "dev-1", ws)
        await _frame(hub, "dev-1", ws, _confirm("a1"))
        await _frame(hub, "dev-1", ws, _confirm("a2"))
        async with _client(port, tok) as c:
            r = await c.post("/api/satellite/approvals/a1/decide", json={"decision": "approve", "password": "nope"})
            assert r.status_code == 401 and ws.of("confirm_decision") == []
            r = await c.post("/api/satellite/approvals/a1/decide", json={"decision": "approve"})
            assert r.status_code == 401 and ws.of("confirm_decision") == []
            r = await c.post("/api/satellite/approvals/a1/decide", json={"decision": "approve", "password": PW})
            assert r.status_code == 200 and r.json()["status"] == "remote_approved"
            assert r.json()["decided_by"] == "a@x.com"
            d = ws.of("confirm_decision")
            assert len(d) == 1 and d[0]["id"] == "a1" and d[0]["decision"] == "approve"
            # decidir de novo: 409, nenhum frame extra
            r = await c.post("/api/satellite/approvals/a1/decide", json={"decision": "approve", "password": PW})
            assert r.status_code == 409
            assert len(ws.of("confirm_decision")) == 1
            r = await c.post("/api/satellite/approvals/a2/decide", json={"decision": "deny"})
            assert r.status_code == 200 and r.json()["status"] == "remote_denied"
            assert ws.of("confirm_decision")[1]["decision"] == "deny"
    finally:
        server.should_exit = True


async def test_other_user_404_expired_410_offline_409(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid, tok = _user(app, "a@x.com", {"can_desktop": True})
        _, tok2 = _user(app, "b@x.com", {"can_desktop": True})
        ws = _device(app, uid, "dev-1")
        hub = app.state.platform.relay_hub
        await _away(hub, "dev-1", ws)
        await _frame(hub, "dev-1", ws, _confirm("a1"))
        await _frame(hub, "dev-1", ws, _confirm("old", expires_at=_iso(-10)))
        async with _client(port, tok2) as c2:
            r = await c2.post("/api/satellite/approvals/a1/decide", json={"decision": "deny"})
            assert r.status_code == 404
            assert (await c2.get("/api/satellite/approvals")).json()["pending"] == []
            assert (await c2.post("/api/satellite/dev-1/desktop-halt")).status_code == 404
        async with _client(port, tok) as c:
            body = (await c.get("/api/satellite/approvals")).json()
            assert [p["id"] for p in body["pending"]] == ["a1"]  # vencida não é pendente
            r = await c.post("/api/satellite/approvals/old/decide", json={"decision": "deny"})
            assert r.status_code == 410
            hub.disconnect("dev-1", ws)  # type: ignore[arg-type]
            r = await c.post("/api/satellite/approvals/a1/decide", json={"decision": "deny"})
            assert r.status_code == 409
            assert ws.of("confirm_decision") == []
            assert (await c.post("/api/satellite/dev-1/desktop-halt")).status_code == 409
    finally:
        server.should_exit = True


async def test_halt_sends_frame_and_away_cleared_on_disconnect(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid, tok = _user(app, "a@x.com", {"can_desktop": True})
        ws = _device(app, uid, "dev-1")
        hub = app.state.platform.relay_hub
        await _away(hub, "dev-1", ws)
        async with _client(port, tok) as c:
            r = await c.post("/api/satellite/dev-1/desktop-halt")
            assert r.status_code == 200 and r.json() == {"ok": True}
            assert len(ws.of("desktop_halt")) == 1 and ws.of("desktop_halt")[0]["reason"]
            assert len((await c.get("/api/satellite/approvals")).json()["away"]) == 1
            hub.disconnect("dev-1", ws)  # type: ignore[arg-type]
            assert hub._away == {}
            assert (await c.get("/api/satellite/approvals")).json()["away"] == []
    finally:
        server.should_exit = True


async def test_requires_desktop_flag(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        _, tok = _user(app, "a@x.com", {})
        async with _client(port, tok) as c:
            assert (await c.get("/api/satellite/approvals")).status_code == 403
    finally:
        server.should_exit = True
