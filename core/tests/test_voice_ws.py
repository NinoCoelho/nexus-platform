"""/voice/ws: auth, can_voice gate, handshake and the audio/event flow."""
import array
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from platform_core import host_policy
from platform_core.server.routes import voice as voice_route

RATE = 16000
FRAME = RATE * 2 // 50


def _tone(ms, amp=3000):
    return array.array("h", [amp if i % 2 else -amp for i in range(RATE * ms // 1000)]).tobytes()


def _silence(ms):
    return b"\x00\x00" * (RATE * ms // 1000)


def _frames(pcm):
    return [pcm[i : i + FRAME] for i in range(0, len(pcm), FRAME)]


class _Store:
    def get_or_create(self, sid, context=None, project_id=None):
        return SimpleNamespace(id=sid or "voice-1", context=context)


@pytest.fixture
def client(monkeypatch):
    async def stt(pcm, rate):
        return "que horas são"

    async def llm_gen(text):
        yield "São três horas. "

    async def tts(sentence):
        return b"\x05\x00" * 480

    monkeypatch.setattr(voice_route, "make_stt", lambda *a: stt)
    monkeypatch.setattr(voice_route, "make_llm", lambda **kw: llm_gen)
    monkeypatch.setattr(voice_route, "make_fast_llm", lambda **kw: kw["full_llm"])
    monkeypatch.setattr(voice_route, "make_tts", lambda rate, **kw: tts)
    app = FastAPI()
    app.include_router(voice_route.router)
    app.state.sessions = _Store()
    app.state.agent = object()
    app.state.job_tracker = object()
    return TestClient(app)


def test_refuses_a_non_loopback_peer_without_token(client):
    # TestClient's peer host is "testclient": not loopback, no token.
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/voice/ws"):
            pass
    assert e.value.code == 4401


def test_refuses_proxied_traffic_even_with_a_token(client, monkeypatch):
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", "secret")
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect(
            "/voice/ws", headers={"authorization": "Bearer secret", "x-forwarded-for": "1.2.3.4"}
        ):
            pass
    assert e.value.code == 4401


def test_accepts_a_valid_bearer_token(client, monkeypatch):
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", "secret")
    with client.websocket_connect("/voice/ws", headers={"authorization": "Bearer secret"}) as ws:
        ws.send_json({"type": "start", "sample_rate": RATE})
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "stop"})


def test_rejects_group_without_can_voice(client, monkeypatch):
    monkeypatch.setattr(voice_route, "ws_authorized", lambda ws: True)
    monkeypatch.setattr(host_policy, "feature_allowed", lambda k: k != "can_voice")
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/voice/ws"):
            pass
    assert e.value.code == 4403


def test_bad_sample_rate_is_refused(client, monkeypatch):
    monkeypatch.setattr(voice_route, "ws_authorized", lambda ws: True)
    with client.websocket_connect("/voice/ws") as ws:
        ws.send_json({"type": "start", "sample_rate": 12345})
        assert ws.receive_json()["type"] == "error"


def test_full_conversation_roundtrip(client, monkeypatch):
    monkeypatch.setattr(voice_route, "ws_authorized", lambda ws: True)
    with client.websocket_connect("/voice/ws") as ws:
        ws.send_json({"type": "start", "sample_rate": RATE, "session_id": "abc"})
        ready = ws.receive_json()
        assert ready == {"type": "ready", "sample_rate": RATE, "session_id": "abc"}
        for f in _frames(_tone(500) + _silence(900)):
            ws.send_bytes(f)
        events, audio = [], 0
        while True:
            msg = ws.receive()
            if msg.get("bytes") is not None:
                audio += len(msg["bytes"])
                continue
            import json

            ev = json.loads(msg["text"])
            events.append(ev)
            if ev["type"] == "transcript" and ev["role"] == "assistant":
                break
        assert events[0]["role"] == "user" and events[0]["text"] == "que horas são"
        assert audio > 0
        ws.send_json({"type": "stop"})
        tail = []
        while True:
            m = ws.receive()
            if m.get("text"):
                import json as _j

                tail.append(_j.loads(m["text"])["type"])
                if tail[-1] == "end":
                    break
        assert tail[-1] == "end"


def test_account_language_header_is_remembered(client, monkeypatch):
    from platform_core import i18n

    monkeypatch.setattr(voice_route, "ws_authorized", lambda ws: True)
    monkeypatch.setattr(i18n, "_account_language", None)
    with client.websocket_connect("/voice/ws", headers={"x-nexus-lang": "pt"}) as ws:
        ws.send_json({"type": "start", "sample_rate": RATE})
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "stop"})
    assert i18n.account_language() == "pt-BR"  # core code for the account language "pt"
