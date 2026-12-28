"""Meeting mode: two-channel capture -> ordered transcript in the vault, /meeting/ws protocol."""
import array
import json
import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from platform_core import host_policy, vault
from platform_core.meeting import MeetingSession, TranscriptFile
from platform_core.server.routes import meeting as meeting_route
from platform_core.voice.vad import EnergyVad

RATE = 16000
FRAME = RATE * 2 // 50  # 20 ms


def _tone(ms, amp=3000):
    """Speech-like enough for the audio gate: a 200 Hz square wave with a syllable-rate envelope."""
    env = lambda i: 0.6 + 0.4 * math.sin(2 * math.pi * 4 * i / RATE)  # noqa: E731
    return array.array("h", [int((amp if i // 40 % 2 else -amp) * env(i)) for i in range(RATE * ms // 1000)]).tobytes()


def _silence(ms):
    return b"\x00\x00" * (RATE * ms // 1000)


def _frames(pcm):
    return [pcm[i : i + FRAME] for i in range(0, len(pcm), FRAME)]


@pytest.fixture
def vault_root(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    monkeypatch.setattr(vault, "_post_write_hooks", lambda rel, content: None)
    monkeypatch.setattr("platform_core.vault_history.record", lambda *a, **k: None, raising=False)
    return tmp_path


def test_transcript_file_lines_and_validation(vault_root):
    tf = TranscriptFile("2026-12-21-1430", "Planejamento\nQ1")
    tf.say("me", "Bom dia   a todos", 3.2)
    tf.say("others", "Bom dia", 65)
    tf.note("text", "lembrar do orçamento", 70)
    tf.note("capture", "", 80, label="Planilha.xlsx")
    body = (vault_root / "meetings/2026-12-21-1430/transcript.md").read_text(encoding="utf-8")
    assert "title: Planejamento Q1" in body
    assert "[00:00:03] **Você:** Bom dia a todos" in body
    assert "[00:01:05] **Outros:** Bom dia" in body
    assert "> **Você escreveu** lembrar do orçamento" in body
    assert "> **Captura: Planilha.xlsx**" in body
    assert tf.lines == 4
    with pytest.raises(ValueError):
        TranscriptFile("../escape")


async def test_two_channels_are_transcribed_in_order_and_junk_is_dropped(vault_root):
    texts = iter(["Primeira fala", "Obrigado.", "Resposta do outro lado"])

    async def stt(pcm, rate):
        return next(texts)

    events = []

    async def emit(ev):
        events.append(ev)

    tf = TranscriptFile("m1")
    m = MeetingSession(RATE, stt, tf, emit)
    m.start()
    for f in _frames(_tone(500) + _silence(900)):
        await m.push("me", f)
    for f in _frames(_tone(500) + _silence(900)):
        await m.push("me", f)  # decoded as the "Obrigado." hallucination
    for f in _frames(_tone(500) + _silence(900)):
        await m.push("others", f)
    await m.note("mark", "momento importante")
    await m.close()
    spoken = [(e["channel"], e["text"]) for e in events if e["type"] == "transcript"]
    assert spoken == [("me", "Primeira fala"), ("others", "Resposta do outro lado")]
    body = (vault_root / "meetings/m1/transcript.md").read_text(encoding="utf-8")
    assert "Obrigado." not in body and "Marcador" in body


async def test_a_sentence_still_being_said_is_filed_on_close(vault_root):
    async def stt(pcm, rate):
        return "frase cortada"

    async def emit(ev):
        pass

    tf = TranscriptFile("m2")
    m = MeetingSession(RATE, stt, tf, emit)
    m.start()
    for f in _frames(_tone(800)):  # no trailing silence: the VAD never ended it
        await m.push("others", f)
    await m.close()
    assert "frase cortada" in (vault_root / "meetings/m2/transcript.md").read_text(encoding="utf-8")


async def test_a_failing_stt_does_not_end_the_meeting(vault_root):
    calls = []

    async def stt(pcm, rate):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return "depois do erro"

    events = []

    async def emit(ev):
        events.append(ev)

    m = MeetingSession(RATE, stt, TranscriptFile("m3"), emit)
    m.start()
    for _ in range(2):
        for f in _frames(_tone(500) + _silence(900)):
            await m.push("me", f)
    await m.close()
    assert [e["type"] for e in events] == ["error", "transcript"]


def test_vad_cuts_a_monologue_into_bounded_utterances():
    vad = EnergyVad(sample_rate=RATE, max_utterance_ms=1000)
    ends = []
    for f in _frames(_tone(3500)):
        ends += [e for e in vad.feed(f) if e.kind == "end"]
    assert len(ends) >= 3
    assert all(len(e.pcm) <= RATE * 2 * 1.1 for e in ends)


@pytest.fixture
def client(vault_root, monkeypatch):
    async def stt(pcm, rate):
        return "olá pessoal"

    monkeypatch.setattr(meeting_route, "_stt_for", lambda lang: stt)
    monkeypatch.setattr(meeting_route, "ws_authorized", lambda ws: True)
    app = FastAPI()
    app.include_router(meeting_route.router)
    return TestClient(app)


def test_ws_refused_when_voice_is_off(client, monkeypatch):
    monkeypatch.setattr(host_policy, "feature_allowed", lambda name: name != "can_voice")
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/meeting/ws"):
            pass
    assert e.value.code == 4403


def test_ws_full_meeting_flow(client, vault_root):
    with client.websocket_connect("/meeting/ws") as ws:
        ws.send_json({"type": "start", "sample_rate": RATE, "title": "Daily", "language": "pt"})
        ready = ws.receive_json()
        assert ready["type"] == "ready" and ready["folder"].startswith("meetings/")
        for f in _frames(_tone(500) + _silence(900)):
            ws.send_bytes(b"\x01" + f)  # channel 1 = system audio
        ws.send_bytes(b"\x07" + _tone(100))  # unknown channel: ignored
        ws.send_json({"type": "note", "kind": "text", "text": "ver o contrato"})
        ws.send_json({"type": "note", "kind": "bogus", "text": "x"})  # unknown kind: ignored
        ws.send_text(json.dumps({"type": "stop"}))
        got = []
        while True:
            ev = ws.receive_json()
            got.append(ev)
            if ev["type"] == "end":
                break
    kinds = [e["type"] for e in got]
    assert "transcript" in kinds and "note" in kinds
    assert got[-1]["lines"] == 2
    body = (vault_root / ready["folder"] / "transcript.md").read_text(encoding="utf-8")
    assert "**Outros:** olá pessoal" in body and "ver o contrato" in body


def test_filed_transcript_reads_in_the_order_things_were_said(vault_root):
    tf = TranscriptFile("m9")
    tf.note("text", "anotado", 70)
    tf.say("others", "depois", 65)
    tf.say("me", "antes", 3)
    tf.say("others", "empate", 65)
    tf.close()
    body = (vault_root / "meetings/m9/transcript.md").read_text(encoding="utf-8")
    order = [ln for ln in body.splitlines() if ln.startswith("[")]
    assert [ln[:10] for ln in order] == ["[00:00:03]", "[00:01:05]", "[00:01:05]", "[00:01:10]"]
    assert "depois" in order[1] and "empate" in order[2]


@pytest.mark.asyncio
async def test_client_stt_say_files_text_validates_and_ignores_audio(vault_root):
    events = []

    async def emit(ev):
        events.append(ev)

    async def never(pcm, rate):
        raise AssertionError("the server must not transcribe in client mode")

    m = MeetingSession(RATE, never, TranscriptFile("m2"), emit, client_stt=True)
    m.start()
    for f in _frames(_tone(500) + _silence(900)):
        await m.push("me", f)  # no VAD in client mode: audio is ignored
    await m.say("me", "  Olá time  ", 3.0)
    await m.say("others", "Obrigado.", 4.0)  # junk
    await m.say("bogus", "x", 5.0)  # unknown channel
    await m.say("others", "y" * 9000, 99999.0)  # clamped
    await m.close()
    got = [e for e in events if e["type"] == "transcript"]
    assert [(e["channel"], e["text"][:8]) for e in got] == [("me", "Olá time"), ("others", "yyyyyyyy")]
    assert len(got[1]["text"]) == 4000 and got[1]["at"] <= 6


def test_ws_client_stt_mode_takes_utterances(client, vault_root):
    with client.websocket_connect("/meeting/ws") as ws:
        ws.send_json({"type": "start", "sample_rate": RATE, "title": "Local", "language": "pt", "stt": "client"})
        ready = ws.receive_json()
        assert ready["stt"] == "client"
        ws.send_json({"type": "utterance", "channel": "others", "at": 1.5, "text": "bom dia"})
        ws.send_json({"type": "utterance", "channel": "me", "at": "x", "text": "ignorada"})
        ws.send_text(json.dumps({"type": "stop"}))
        got = []
        while True:
            ev = ws.receive_json()
            got.append(ev)
            if ev["type"] == "end":
                break
    assert [e["text"] for e in got if e["type"] == "transcript"] == ["bom dia"]
    assert got[-1]["lines"] == 1


async def test_language_can_be_pinned_after_the_start(monkeypatch):
    seen = []

    async def fake(wav, mime, language=None, realtime=False):
        seen.append(language)
        return "x"

    monkeypatch.setattr("platform_core.multimodal.transcribe_bytes", fake)
    stt = meeting_route._stt_for("auto")
    await stt(b"\x00\x00" * 160, 16000)
    stt.pin("en")
    await stt(b"\x00\x00" * 160, 16000)
    stt.pin(None)
    await stt(b"\x00\x00" * 160, 16000)
    assert seen == [None, "en", None]


def test_insight_engine_follows_a_language_change():
    from platform_core.meeting.insights import InsightEngine

    async def noop(*a, **k):
        return ""

    e = InsightEngine(noop, noop, "auto")
    assert "mostly spoken" in e._lang
    e.set_language("fr")
    assert e._lang == "French"
    e.set_language("xx")
    assert "mostly spoken" in e._lang


def test_ws_language_control_frames_are_accepted_and_junk_is_ignored(client, vault_root):
    with client.websocket_connect("/meeting/ws") as ws:
        ws.send_json({"type": "start", "sample_rate": RATE, "title": "L", "stt": "client"})
        assert ws.receive_json()["type"] == "ready"
        for lang in ("pt", "auto", "../etc", 7, "english"):
            ws.send_json({"type": "language", "lang": lang})
        ws.send_json({"type": "utterance", "channel": "me", "at": 1, "text": "ainda funciona"})
        ws.send_text(json.dumps({"type": "stop"}))
        got = []
        while True:
            ev = ws.receive_json()
            got.append(ev)
            if ev["type"] == "end":
                break
    assert [e["text"] for e in got if e["type"] == "transcript"] == ["ainda funciona"]
