"""Voice adapters: audio helpers, STT/TTS bindings, LLM-over-chat-turn bridge."""
import array
import io
import wave

import pytest

from platform_core.server.events import SessionEvent
from platform_core.server.services import chat_turn_runner, turn_launcher
from platform_core.tts.base import SynthResult
from platform_core.voice import adapters as na
from platform_core.voice.audio import pcm_to_wav, resample_pcm16


def test_resample_changes_length_proportionally_and_keeps_level():
    src = array.array("h", [1000] * 2205).tobytes()  # 100 ms @ 22.05k
    out = resample_pcm16(src, 22050, 24000)
    assert abs(len(out) // 2 - 2400) <= 1
    assert set(array.array("h", out)) == {1000}
    assert resample_pcm16(src, 22050, 22050) is src


def test_pcm_to_wav_header_roundtrip():
    wav = pcm_to_wav(b"\x01\x00" * 50, 16000)
    with wave.open(io.BytesIO(wav)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
        assert w.getnframes() == 50


async def test_stt_wraps_pcm_as_wav(monkeypatch):
    seen = {}

    async def fake(data, mime, language=None, realtime=False):
        seen["mime"] = mime
        with wave.open(io.BytesIO(data)) as w:
            seen["rate"] = w.getframerate()
        return "olá"

    monkeypatch.setattr("platform_core.multimodal.transcribe_bytes", fake)
    assert await na.make_stt()(b"\x00\x00" * 160, 16000) == "olá"
    assert seen == {"mime": "audio/wav", "rate": 16000}


async def test_tts_resamples_piper_wav_to_session_rate(monkeypatch):
    wav = pcm_to_wav(array.array("h", [500] * 2205).tobytes(), 22050)

    async def fake(text, **kw):
        return SynthResult(audio=wav, mime="audio/wav")

    monkeypatch.setattr("platform_core.tts.synthesize", fake)
    pcm = await na.make_tts(24000)("oi")
    assert abs(len(pcm) // 2 - 2400) <= 1


async def test_tts_without_audio_is_an_error(monkeypatch):
    async def fake(text, **kw):
        return SynthResult(audio=None, mime="")

    monkeypatch.setattr("platform_core.tts.synthesize", fake)
    from platform_core.tts import TTSError

    with pytest.raises(TTSError):
        await na.make_tts(24000)("oi")


class _Store:
    def __init__(self, events):
        self._events = events

    async def subscribe_with_replay(self, sid, client="web"):
        for ev in self._events:
            yield ev


class _Outcome:
    def __init__(self, error=None):
        self.error = error


def _patch_launch(monkeypatch, outcome=None):
    calls = {"launch": [], "cancel": []}

    async def launch(**kw):
        calls["launch"].append(kw)
        return outcome or _Outcome()

    monkeypatch.setattr(turn_launcher, "launch_turn", launch)
    monkeypatch.setattr(
        chat_turn_runner, "cancel_running_turn", lambda sid, **k: calls["cancel"].append(sid)
    )
    return calls


def _ev(kind, **data):
    return SessionEvent(kind=kind, data=data)


class _Sess:
    id = "s1"


async def _collect(llm, text="oi"):
    return [d async for d in llm(text)]


async def test_llm_streams_deltas_until_turn_settled(monkeypatch):
    calls = _patch_launch(monkeypatch)
    store = _Store([
        _ev("turn_started"),
        _ev("delta", text="Olá. "),
        _ev("tool_call", name="vault_read"),
        _ev("delta", text="Tudo certo."),
        _ev("done"),
        _ev("turn_settled"),
        _ev("delta", text="never"),
    ])
    llm = na.make_llm(agent=object(), store=store, tracker=object(), session=_Sess())
    assert await _collect(llm) == ["Olá. ", "Tudo certo."]
    k = calls["launch"][0]
    assert k["message"] == "oi" and k["origin"] == na.VOICE_SURFACE
    assert not k.get("is_voice")  # the runner's spoken ack must stay off
    assert calls["cancel"] == []  # finished normally -> nothing to cancel


async def test_llm_announces_hitl_and_keeps_waiting(monkeypatch):
    _patch_launch(monkeypatch)
    store = _Store([_ev("user_request"), _ev("delta", text="Feito."), _ev("turn_settled")])
    llm = na.make_llm(agent=object(), store=store, tracker=object(), session=_Sess())
    assert await _collect(llm) == [na.NEEDS_SCREEN, "Feito."]


async def test_llm_rejected_launch_raises(monkeypatch):
    _patch_launch(monkeypatch, _Outcome(error="busy"))
    llm = na.make_llm(agent=object(), store=_Store([]), tracker=object(), session=_Sess())
    with pytest.raises(RuntimeError, match="busy"):
        await _collect(llm)


async def test_llm_cancels_the_turn_when_abandoned_midway(monkeypatch):
    calls = _patch_launch(monkeypatch)
    store = _Store([_ev("delta", text="Primeira. "), _ev("delta", text="Segunda.")])
    llm = na.make_llm(agent=object(), store=store, tracker=object(), session=_Sess())
    gen = llm("oi")
    assert await gen.__anext__() == "Primeira. "
    await gen.aclose()  # what barge-in does
    assert calls["cancel"] == ["s1"]


async def test_stt_uses_the_account_language_as_a_hint(monkeypatch):
    seen = {}

    async def fake(data, mime, language=None, realtime=False):
        seen["language"] = language
        return "ok"

    monkeypatch.setattr("platform_core.multimodal.transcribe_bytes", fake)
    monkeypatch.setattr("platform_core.i18n.account_language", lambda: "pt-BR")  # core code, not ISO
    await na.make_stt()(b"\x00\x00" * 160, 16000)
    assert seen["language"] == "pt"


async def test_transcribe_language_hint_never_overrides_the_config(monkeypatch):
    from platform_core import multimodal
    from platform_core.config_file import TranscriptionConfig

    used = []

    def fake_local(path, cfg):
        used.append(cfg.language)
        return "x"

    class _Cfg:
        def __init__(self, lang):
            self.transcription = TranscriptionConfig(language=lang)

    monkeypatch.setattr("platform_core.server.transcribe._local_transcribe", fake_local)
    monkeypatch.setattr("platform_core.config_file.load", lambda: _Cfg(""))
    await multimodal.transcribe_bytes(b"RIFF", "audio/wav", language="pt")      # empty config -> hint
    monkeypatch.setattr("platform_core.config_file.load", lambda: _Cfg("es"))
    await multimodal.transcribe_bytes(b"RIFF", "audio/wav", language="pt")      # explicit config wins
    await multimodal.transcribe_bytes(b"RIFF", "audio/wav")                     # no hint -> untouched
    assert used == ["pt", "es", "es"]


def test_first_chunk_may_end_at_a_comma_but_later_ones_wait_for_the_sentence():
    from platform_core.voice.sentences import SentenceChunker

    c = SentenceChunker()
    out = c.feed("Claro, vou olhar a sua agenda de amanhã de manhã, e já te conto o resultado. Depois, mais")
    assert out[0] == "Claro, vou olhar a sua agenda de amanhã de manhã,"
    assert out[1] == "e já te conto o resultado."
    assert c.feed(" uma coisa, ok. ") == ["Depois, mais uma coisa, ok."]


class _FakeProvider:
    def __init__(self, events):
        self.events, self.calls = events, []

    async def chat_stream(self, messages, *, tools=None, model=None, max_tokens=None, extra_payload=None):
        self.calls.append(messages)
        for e in self.events:
            yield e


class _FakeAgent:
    def __init__(self, provider):
        self.p = provider

    def _resolve_provider(self, target):
        return self.p, "up"


async def _gather(llm, text):
    return "".join([d async for d in llm(text)])


async def test_fast_path_answers_directly_and_remembers():
    from platform_core.voice.adapters import make_fast_llm

    p = _FakeProvider([{"type": "delta", "text": "Paris."}, {"type": "finish", "tool_calls": []}])

    async def full(t):
        raise AssertionError("must not escalate")
        yield ""

    llm = make_fast_llm(agent=_FakeAgent(p), full_llm=full, lang="pt")
    assert await _gather(llm, "capital da França?") == "Paris."
    await _gather(llm, "e da Itália?")
    assert len(p.calls[1]) == 4  # system + previous pair + new user


async def test_fast_path_escalates_with_use_agent():
    from platform_core.voice.adapters import make_fast_llm

    p = _FakeProvider(
        [{"type": "finish", "tool_calls": [{"id": "1", "name": "use_agent", "arguments": {"request": "agenda de amanhã"}}]}]
    )
    seen = []

    async def full(t):
        seen.append(t)
        yield "Você tem reunião às 9."

    llm = make_fast_llm(agent=_FakeAgent(p), full_llm=full, lang="pt")
    out = await _gather(llm, "o que tenho amanhã?")
    assert out == "Vou verificar. Você tem reunião às 9."
    assert seen[0].startswith("agenda de amanhã")


async def test_fast_path_falls_back_when_the_model_call_fails():
    from platform_core.voice.adapters import make_fast_llm

    class Boom(_FakeProvider):
        async def chat_stream(self, *a, **k):
            raise RuntimeError("down")
            yield {}

    async def full(t):
        yield "ok pelo agente"

    llm = make_fast_llm(agent=_FakeAgent(Boom([])), full_llm=full, lang="en")
    assert await _gather(llm, "hi") == "ok pelo agente"


async def test_tts_pins_the_language_for_the_whole_call(monkeypatch):
    import platform_core.voice.adapters as na

    seen = {}

    async def fake(text, **kw):
        seen.update(kw)
        raise na.wav_to_pcm.__class__ and RuntimeError("stop")

    monkeypatch.setattr("platform_core.tts.synthesize", fake)
    try:
        await na.make_tts(24000, lang="pt")("hello there")
    except RuntimeError:
        pass
    assert seen["lang"] == "pt"


async def test_set_language_switches_reply_language_and_voice():
    from platform_core.voice.adapters import VoiceLang, make_fast_llm

    state = VoiceLang("pt-BR")
    assert state.code == "pt"
    p = _FakeProvider(
        [{"type": "finish", "tool_calls": [{"id": "1", "name": "set_language", "arguments": {"language": "en"}}]}]
    )

    async def full(t):
        raise AssertionError("no escalation")
        yield ""

    llm = make_fast_llm(agent=_FakeAgent(p), full_llm=full, lang=state)
    assert await _gather(llm, "responde em inglês") == "Sure, I'll speak English now."
    assert state.code == "en"
    await _gather(llm, "hi")
    assert "English" in p.calls[1][0].content  # next prompt is in the new language


def test_voice_lang_rejects_languages_without_a_voice():
    from platform_core.voice.adapters import VoiceLang

    v = VoiceLang("xx")
    assert v.code == "en" and not v.set("fr") and v.set("PT-br") and v.code == "pt"


async def test_quiet_agent_gets_spoken_progress_and_notify_is_spoken(monkeypatch):
    import asyncio

    _patch_launch(monkeypatch)
    monkeypatch.setattr(na, "QUIET_SECS", 0.05)

    class Slow:
        async def subscribe_with_replay(self, sid, client="web"):
            yield SessionEvent(kind="voice_ack", data={"kind": "notify", "transcript": "Consultando a agenda"})
            await asyncio.sleep(0.12)
            yield _ev("delta", text="Pronto.")
            yield _ev("turn_settled")

    llm = na.make_llm(agent=object(), store=Slow(), tracker=object(), session=_Sess())
    out = await _collect(llm)
    assert out[0] == "Consultando a agenda. "
    assert na.STILL_WORKING[0] in out and out[-1] == "Pronto."


async def test_fast_path_tries_thinking_variants_until_one_is_accepted():
    from platform_core.voice.adapters import make_fast_llm

    tried = []

    class Picky(_FakeProvider):
        async def chat_stream(self, messages, *, tools=None, model=None, max_tokens=None, extra_payload=None):
            tried.append(extra_payload)
            if extra_payload and "thinking" in extra_payload:
                raise RuntimeError("HTTP 400")
            yield {"type": "delta", "text": "Roma."}
            yield {"type": "finish", "tool_calls": []}

    async def full(t):
        raise AssertionError("no escalation")
        yield ""

    llm = make_fast_llm(agent=_FakeAgent(Picky([])), full_llm=full, lang="pt")
    assert await _gather(llm, "capital da Itália?") == "Roma."
    assert tried == [{"thinking": {"type": "disabled"}}, {"reasoning_effort": "low"}]
