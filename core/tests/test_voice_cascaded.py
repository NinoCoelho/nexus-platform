"""Cascaded voice: VAD endpointing, sentence streaming, barge-in."""
import asyncio
import array
import io
import wave

from platform_core.voice import VoiceConfig
from platform_core.voice.cascaded import CascadedBackend, wav_to_pcm
from platform_core.voice.sentences import SentenceChunker, clean_for_speech
from platform_core.voice.vad import EnergyVad

RATE = 24000
FRAME = RATE * 2 // 50  # 20 ms


def _tone(ms: int, amp: int = 3000) -> bytes:
    n = RATE * ms // 1000
    return array.array("h", [amp if i % 2 else -amp for i in range(n)]).tobytes()


def _silence(ms: int) -> bytes:
    return b"\x00\x00" * (RATE * ms // 1000)


def _frames(pcm: bytes):
    for i in range(0, len(pcm), FRAME):
        yield pcm[i : i + FRAME]


def test_vad_finds_one_utterance_with_preroll():
    vad = EnergyVad(sample_rate=RATE)
    events = []
    for f in _frames(_silence(400) + _tone(500) + _silence(900)):
        events += vad.feed(f)
    assert [e.kind for e in events] == ["start", "end"]
    # utterance includes preroll + speech + hangover, not the whole 1.8 s
    assert len(events[1].pcm) > len(_tone(500))


def test_vad_ignores_blips_shorter_than_min_speech():
    vad = EnergyVad(sample_rate=RATE)
    events = []
    for f in _frames(_tone(40) + _silence(900)):
        events += vad.feed(f)
    assert [e.kind for e in events] == ["start"]


def test_sentence_chunker_streams_and_strips_markdown():
    c = SentenceChunker()
    out = []
    for d in ["Olá, tudo ", "bem? Eu sou o **Nexus**. ", "Posso ajudar", " com `isso`."]:
        out += c.feed(d)
    out += c.flush()
    assert out == ["Olá, tudo bem?", "Eu sou o Nexus.", "Posso ajudar com isso."]
    assert clean_for_speech("## Título\n- item [link](http://x)") == "Título item link"


def test_wav_to_pcm_roundtrip():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"\x01\x00" * 100)
    pcm, rate = wav_to_pcm(buf.getvalue())
    assert rate == 22050 and len(pcm) == 200


async def test_full_turn_streams_sentences_to_audio():
    async def stt(pcm, rate):
        return "que horas são"

    async def llm(text):
        assert text == "que horas são"
        for d in ["São três horas. ", "Mais algo?"]:
            yield d

    spoken = []

    async def tts(sentence):
        spoken.append(sentence)
        return b"\x01\x02" * 1000

    b = CascadedBackend(stt, llm, tts)
    await b.start(VoiceConfig(sample_rate=RATE))
    for f in _frames(_tone(500) + _silence(900)):
        await b.push_audio(f)
    evs = []
    async for ev in b.events():
        evs.append(ev)
        if ev.kind == "transcript" and ev.role == "assistant":
            break
    assert evs[0].kind == "transcript" and evs[0].role == "user"
    assert spoken == ["São três horas.", "Mais algo?"]
    assert any(e.kind == "audio_out" for e in evs)
    assert evs[-1].text == "São três horas. Mais algo?"
    await b.close()


async def test_barge_in_cancels_reply_and_emits_interrupt():
    started = asyncio.Event()

    async def stt(pcm, rate):
        return "fala muito"

    async def llm(text):
        yield "Primeira frase longa o bastante. "
        started.set()
        await asyncio.sleep(10)  # would speak forever
        yield "nunca chega."

    async def tts(sentence):
        return b"\x01\x02" * 100

    b = CascadedBackend(stt, llm, tts)
    await b.start(VoiceConfig(sample_rate=RATE))
    for f in _frames(_tone(500) + _silence(900)):
        await b.push_audio(f)
    await asyncio.wait_for(started.wait(), 2)
    for f in _frames(_tone(100)):  # user talks over the agent
        await b.push_audio(f)
    kinds = []
    async for ev in b.events():
        kinds.append(ev.kind)
        if ev.kind == "interrupt":
            break
    assert "interrupt" in kinds
    assert b._reply.cancelled() or b._reply.done()
    await b.close()


async def test_stt_failure_becomes_error_event():
    async def stt(pcm, rate):
        raise RuntimeError("whisper down")

    async def llm(text):
        yield "x"

    async def tts(s):
        return b""

    b = CascadedBackend(stt, llm, tts)
    await b.start(VoiceConfig(sample_rate=RATE))
    for f in _frames(_tone(500) + _silence(900)):
        await b.push_audio(f)
    ev = await asyncio.wait_for(anext(b.events()), 2)
    assert ev.kind == "error" and "whisper down" in ev.text
    await b.close()


async def test_filler_is_spoken_once_when_the_llm_is_slow():
    import asyncio

    from platform_core.voice.cascaded import CascadedBackend
    from platform_core.voice.base import VoiceConfig

    spoken: list[str] = []

    async def stt(pcm, rate):
        return "oi"

    async def llm(text):
        await asyncio.sleep(0.15)
        yield "Resposta final completa aqui. "

    async def tts(s):
        spoken.append(s)
        return b"\0\0" * 10

    b = CascadedBackend(stt, llm, tts, filler="Um instante.", filler_after=0.05)
    await b.start(VoiceConfig(sample_rate=16000))
    await b._turn(b"\0\0" * 100)
    assert spoken == ["Um instante.", "Resposta final completa aqui."]

    spoken.clear()

    async def fast(text):
        yield "Resposta rápida e completa. "

    b = CascadedBackend(stt, fast, tts, filler="Um instante.", filler_after=0.2)
    await b.start(VoiceConfig(sample_rate=16000))
    await b._turn(b"\0\0" * 100)
    assert spoken == ["Resposta rápida e completa."]


async def test_typed_text_is_handled_like_a_spoken_sentence():
    stt_calls = []

    async def stt(pcm, rate):
        stt_calls.append(1)
        return "nunca"

    async def llm(text):
        assert text == "use o tom formal"
        yield "Certo."

    async def tts(sentence):
        return b"\x01\x02" * 100

    b = CascadedBackend(stt, llm, tts)
    await b.start(VoiceConfig(sample_rate=RATE))
    await b.submit_text("   ")  # blank is ignored
    await b.submit_text("use o tom formal")
    evs = []
    async for ev in b.events():
        evs.append(ev)
        if ev.kind == "transcript" and ev.role == "assistant":
            break
    assert not stt_calls  # no STT for typed text
    assert (evs[0].kind, evs[0].role, evs[0].text) == ("transcript", "user", "use o tom formal")
    assert evs[-1].text == "Certo."
    await b.close()
