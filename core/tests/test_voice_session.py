"""VoiceSession policy: can_voice gate, tool routing, event forwarding."""
import asyncio

import pytest

from platform_core import host_policy
from platform_core.voice import VoiceConfig, VoiceEvent, VoiceNotAllowed, VoiceSession
from platform_core.voice.fake import FakeBackend


async def _mic():
    yield b"\x00\x01" * 480
    yield b"\x02\x03" * 480


def _run(backend, dispatch=None, emitted=None):
    emitted = [] if emitted is None else emitted

    async def emit(ev):
        emitted.append(ev)

    async def default_dispatch(name, args):
        return f"ok:{name}", False

    s = VoiceSession(backend, VoiceConfig(), dispatch or default_dispatch, emit)
    asyncio.run(asyncio.wait_for(s.run(_mic()), 2))
    return emitted


def test_forwards_events_and_streams_mic_audio():
    script = [
        VoiceEvent("transcript", text="oi", role="user", final=True),
        VoiceEvent("audio_out", audio=b"abc"),
        VoiceEvent("end"),
    ]
    b = FakeBackend(script)
    got = _run(b)
    assert [e.kind for e in got] == ["transcript", "audio_out", "end"]
    assert b.closed


def test_tool_calls_are_dispatched_and_result_returned_not_forwarded():
    b = FakeBackend(
        [VoiceEvent("tool_call", call_id="c1", name="vault_read", args={"p": 1}), VoiceEvent("end")]
    )
    seen = []

    async def dispatch(name, args):
        seen.append((name, args))
        return "contents", False

    got = _run(b, dispatch)
    assert seen == [("vault_read", {"p": 1})]
    assert b.tool_results == [("c1", "contents", False)]
    assert [e.kind for e in got] == ["end"]


def test_tool_exception_becomes_error_result():
    b = FakeBackend([VoiceEvent("tool_call", call_id="c1", name="x"), VoiceEvent("end")])

    async def dispatch(name, args):
        raise RuntimeError("boom")

    _run(b, dispatch)
    assert b.tool_results[0][0] == "c1" and b.tool_results[0][2] is True


def test_refuses_when_group_lacks_can_voice(monkeypatch):
    monkeypatch.setattr(host_policy, "feature_allowed", lambda k: k != "can_voice")
    b = FakeBackend([VoiceEvent("end")])
    with pytest.raises(VoiceNotAllowed):
        _run(b)
    assert b.config is None
