# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Gateway /api/voice/ws: auth, can_voice, limits and the relay to the worker."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import threading
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from nexus_platform_server import routes_voice


class _Handle:
    def __init__(self, uds_path="/nonexistent"):
        self.uds_path = uds_path
        self.active_streams = 0


class _Sup:
    def __init__(self, handle=None, fail=False):
        self.handle = handle or _Handle()
        self.fail = fail
        self.touched = 0

    async def ensure(self, user_id):
        if self.fail:
            raise RuntimeError("boom")
        return self.handle

    def touch(self, h):
        self.touched += 1


def _app(*, flags=None, principal="u1", sup=None):
    plan = {"flags_json": json.dumps(flags or {})}
    app = FastAPI()
    app.include_router(routes_voice.router)
    seen = {}

    def principal_from_bearer(req):
        seen["authorization"] = req.headers.get("authorization")
        return SimpleNamespace(user_id=principal, role="user") if principal else None

    app.state.platform = SimpleNamespace(
        auth=SimpleNamespace(principal_from_bearer=principal_from_bearer),
        supervisor=sup or _Sup(),
        store=SimpleNamespace(
            get_user=lambda uid: {"id": uid, "plan_id": "p"}, get_plan=lambda pid: plan
        ),
    )
    app.state.seen = seen
    return app


def _closed(client, **kw):
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/api/voice/ws", **kw):
            pass
    return e.value.code


def test_unauthenticated_is_4401_before_accept():
    assert _closed(TestClient(_app(principal=None))) == 4401


def test_group_without_can_voice_is_4403():
    assert _closed(TestClient(_app(flags={"can_voice": False}))) == 4403


def test_query_token_is_folded_into_the_bearer_header():
    app = _app()
    client = TestClient(app)
    # worker connect fails (nonexistent socket) — we only care that auth saw the token
    with client.websocket_connect("/api/voice/ws?token=abc") as ws:
        assert ws.receive_json()["text"] == "worker unavailable"
    assert app.state.seen["authorization"] == "Bearer abc"


def test_unavailable_worker_is_reported_and_closes_1013():
    app = _app(sup=_Sup(fail=True))
    client = TestClient(app)
    with client.websocket_connect("/api/voice/ws?token=t") as ws:
        assert ws.receive_json() == {"type": "error", "text": "worker unavailable"}
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
    assert e.value.code == 1013
    assert app.state.voice_slots["u1"] == 0  # slot released


def test_per_user_concurrency_cap(monkeypatch):
    app = _app()
    app.state.voice_slots = {"u1": routes_voice.MAX_CONCURRENT_PER_USER}
    assert _closed(TestClient(app), headers={"authorization": "Bearer t"}) == 4429


@pytest.fixture
def sock(request):
    """macOS limits AF_UNIX paths to ~104 bytes; pytest's tmp_path is longer."""
    d = tempfile.mkdtemp(prefix="vw")
    yield f"{d}/s"
    shutil.rmtree(d, ignore_errors=True)


class _UdsWorker:
    """A real websocket server on a unix socket (in its own thread/loop)."""

    def __init__(self, path, handler):
        self.path, self.handler = str(path), handler
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def __enter__(self):
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()
        assert self._ready.wait(5)
        return self

    def __exit__(self, *a):
        self._loop.call_soon_threadsafe(self._stop.set)
        self._t.join(5)

    def _run(self):
        from websockets.asyncio.server import unix_serve

        async def main():
            self._loop = asyncio.get_running_loop()
            self._stop = asyncio.Event()
            async with unix_serve(self.handler, self.path):
                self._ready.set()
                await self._stop.wait()

        asyncio.run(main())


def test_relays_binary_and_text_both_ways_over_a_unix_socket(sock):
    got = []

    async def worker(ws):
        async for m in ws:
            got.append(m)
            if isinstance(m, bytes):
                await ws.send(m[::-1])  # audio comes back reversed
            elif "stop" in m:
                await ws.close()
            else:
                await ws.send('{"type":"ready"}')

    with _UdsWorker(sock, worker):
        sup = _Sup(_Handle(str(sock)))
        app = _app(sup=sup)
        client = TestClient(app)
        with client.websocket_connect("/api/voice/ws?token=t") as ws:
            ws.send_json({"type": "start", "sample_rate": 24000})
            assert ws.receive_json() == {"type": "ready"}
            assert sup.handle.active_streams == 1  # worker kept alive during the call
            ws.send_bytes(b"\x01\x02\x03")
            assert ws.receive_bytes() == b"\x03\x02\x01"
            ws.send_json({"type": "stop"})
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_json()
            assert e.value.code == 1000
    assert json.loads(got[0]) == {"type": "start", "sample_rate": 24000}
    assert sup.handle.active_streams == 0
    assert app.state.voice_slots["u1"] == 0
    assert sup.touched > 0


def test_worker_refusal_code_reaches_the_client(sock):
    async def worker(ws):
        await ws.close(code=4403)

    with _UdsWorker(sock, worker):
        client = TestClient(_app(sup=_Sup(_Handle(str(sock)))))
        with client.websocket_connect("/api/voice/ws?token=t") as ws:
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_json()
    assert e.value.code == 4403


def test_oversized_client_frames_are_dropped_not_forwarded(sock):
    got = []

    async def worker(ws):
        async for m in ws:
            got.append(m)
            if m == b"bye":
                await ws.close()
            else:
                await ws.send("ack")

    with _UdsWorker(sock, worker):
        client = TestClient(_app(sup=_Sup(_Handle(str(sock)))))
        with client.websocket_connect("/api/voice/ws?token=t") as ws:
            ws.send_bytes(b"x" * (routes_voice.MAX_FRAME_BYTES + 1))
            ws.send_bytes(b"ok")
            assert ws.receive_text() == "ack"
            ws.send_bytes(b"bye")
            with pytest.raises(WebSocketDisconnect):
                ws.receive_text()
    assert got == [b"ok", b"bye"]


def test_account_language_rides_the_worker_handshake(sock):
    seen = {}

    async def worker(ws):
        seen["lang"] = ws.request.headers.get("x-nexus-lang")
        seen["auth"] = ws.request.headers.get("authorization")
        await ws.close()

    with _UdsWorker(sock, worker):
        app = _app(sup=_Sup(_Handle(sock)))
        # the account (not the client) decides the language
        app.state.platform.store.get_user = lambda uid: {"id": uid, "plan_id": "p", "language": "pt"}
        with TestClient(app).websocket_connect("/api/voice/ws?token=t", headers={"x-nexus-lang": "es"}) as ws:
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
    assert seen == {"lang": "pt", "auth": None}  # client headers are not forwarded


def test_meeting_socket_shares_the_gate_and_has_its_own_cap():
    from nexus_platform_server import routes_meeting

    app = _app(flags={"can_voice": False})
    app.include_router(routes_meeting.router)
    with pytest.raises(WebSocketDisconnect) as e:
        with TestClient(app).websocket_connect("/api/meeting/ws"):
            pass
    assert e.value.code == 4403

    app = _app()
    app.include_router(routes_meeting.router)
    app.state.meeting_slots = {"u1": routes_meeting.MAX_CONCURRENT_PER_USER}
    with pytest.raises(WebSocketDisconnect) as e:
        with TestClient(app).websocket_connect("/api/meeting/ws?token=t"):
            pass
    assert e.value.code == 4429
