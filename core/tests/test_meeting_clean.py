# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Transcript cleanup: audio gate, hallucinations, echo of the speakers in the microphone, junk."""
import array
import math
import random

import pytest

from platform_core import vault
from platform_core.meeting import MeetingSession, TranscriptFile
from platform_core.meeting.clean import LiveFilter, clean_text, has_speech, is_filler, is_hallucination, is_noise_text

RATE = 16000


def _pcm(values):
    return array.array("h", [int(v) for v in values]).tobytes()


def _voice(secs, f0=140.0, amp=4000.0, rate=RATE):
    """Vowel-like: harmonics with a formant near 600 Hz and a syllable-rate envelope."""
    harmonics = [(f0 * k, (1 + 4 * math.exp(-(((f0 * k - 600) / 250) ** 2))) / k) for k in range(1, 25)]
    out = []
    for i in range(int(rate * secs)):
        t = i / rate
        v = sum(w * math.sin(2 * math.pi * f * t) for f, w in harmonics)
        out.append(max(-32767, min(32767, v * (0.6 + 0.4 * math.sin(2 * math.pi * 4 * t)) * amp)))
    return _pcm(out)


def test_audio_gate_rejects_silence_hiss_and_hum_and_keeps_voice():
    assert not has_speech(b"")
    assert not has_speech(bytes(RATE * 4))
    rnd = random.Random(7)
    for amp in (150, 3000, 12000):
        assert not has_speech(_pcm(rnd.randint(-amp, amp) for _ in range(RATE * 2))), amp
    assert not has_speech(_pcm(3000 * math.sin(2 * math.pi * 60 * i / RATE) for i in range(RATE * 2))), "hum"
    assert has_speech(_voice(2.0))
    assert has_speech(_voice(1.0, 220, 2500))
    assert has_speech(_voice(0.3))
    assert has_speech(bytes(RATE * 6) + _voice(1.5) + bytes(RATE * 6))
    assert not has_speech(_voice(2.0, amp=40))
    assert has_speech(_voice(0.5, rate=48000), 48000)


def test_foreign_alphabets_are_dropped_only_when_the_language_is_known():
    assert is_hallucination("Ой, Жованни", "pt")
    assert is_hallucination("ご視聴ありがとうございました", "en")
    assert not is_hallucination("Ой, Жованни", "ru")
    assert not is_hallucination("Ой, Жованни")
    assert not is_hallucination("A reunião com a Яндекс foi boa, vamos seguir com o plano", "pt")


def test_loops_stock_phrases_and_too_much_text_for_the_audio():
    assert is_hallucination("obrigado pela atenção " * 8, "pt", 8)
    assert is_hallucination("Legendas pela comunidade Amara.org")
    assert is_hallucination("Thanks for watching!", "en", 2)
    assert is_hallucination("x" * 80, duration=0.5)
    assert not is_hallucination("x" * 80), "no audio length (client STT): not judged"
    assert not is_hallucination("Vamos começar então, pessoal.", duration=1)
    long = "we should subscribe to the premium plan for the whole team because the discount only applies yearly"
    assert not is_hallucination(long, "en", 9)


def test_tags_and_lone_interjections():
    for t in ("*crying*", "[Music]", "(laughs)", "*thud* *thud*", " [BLANK_AUDIO] "):
        assert is_noise_text(t), t
    for t in ("*note* the budget is final", "hello"):
        assert not is_noise_text(t), t
    for t in ("Okay.", "Ha, ha", "Disculpe", "Oh", "you", "Peace."):
        assert is_filler(t) and is_hallucination(t), t
    assert not is_hallucination("Okay, let us start with the budget.")
    assert not is_hallucination("Sim.")


def test_live_filter_repeats_are_counted_per_channel():
    f = LiveFilter()
    assert [f.accept("me", t, i) for i, t in enumerate(("Sim.", "Sim.", "sim", "Sim!"))] == [True, True, True, False]
    assert f.accept("others", "Sim.", 5)
    assert f.accept("me", "Agora vamos para o próximo ponto da pauta", 6)


def test_live_echo_drops_the_microphone_copy_within_the_window():
    f = LiveFilter()
    line = "let us revisit the pricing model next week"
    assert f.accept("others", line, 60)
    assert not f.accept("me", line, 64)
    assert not f.accept("me", "let us revisit the pricing model", 55)
    assert f.accept("me", line, 80)
    assert f.accept("me", "I will prepare the slides", 62)
    assert f.accept("me", "pricing model", 63), "too short to call it a copy"


def _doc(*lines):
    return "---\nmeeting: x\n---\n\n# Transcrição\n\n" + "\n".join(lines) + "\n"


def test_file_echo_even_when_the_copy_comes_first():
    out, n = clean_text(_doc(
        "[00:01:00] **Outros:** we should move the launch to the second week of March",
        "[00:01:04] **Você:** we should move the launch to the second week of march",
        "[00:01:55] **Você:** vamos revisar o orçamento do proximo trimestre",
        "[00:02:00] **Outros:** vamos revisar o orçamento do próximo trimestre amanhã",
        "[00:03:00] **Você:** we should move the launch to the second week of March",
    ))
    assert n == 2
    assert "[00:01:04]" not in out and "[00:01:55]" not in out and "[00:03:00]" in out


def test_file_tags_and_isolated_fillers_go_but_fillers_inside_talk_and_notes_stay():
    out, n = clean_text(_doc(
        "[00:00:05] **Você:** *crying*",
        "[00:00:50] **Outros:** Okay.",
        "[00:01:00] > **Você escreveu** ok",
        "[00:03:00] **Outros:** so the plan is to hire two engineers this quarter",
        "[00:03:03] **Você:** Okay.",
        "[00:07:00] **Outros:** *thud*",
    ))
    assert n == 3
    assert "[00:03:03] **Você:** Okay." in out and "> **Você escreveu** ok" in out


def test_file_bursts_of_short_lines_go_but_two_short_answers_stay_and_it_is_idempotent():
    doc = _doc(
        "[00:00:00] **Outros:** can everybody hear me properly on the call",
        *(f"[00:10:{i * 5:02d}] **Você:** {w}" for i, w in enumerate(("Sim.", "Certo.", "Isso.", "Pois é."))),
        "[00:20:00] **Você:** Sim.",
        "[00:20:04] **Outros:** Certo.",
    )
    out, n = clean_text(doc)
    assert n == 4 and "[00:20:00]" in out and "[00:20:04]" in out
    assert clean_text(out) == (out, 0)


@pytest.fixture
def vault_root(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    monkeypatch.setattr(vault, "_post_write_hooks", lambda rel, content: None)
    monkeypatch.setattr("platform_core.vault_history.record", lambda *a, **k: None, raising=False)
    return tmp_path


async def test_client_text_is_filtered_and_the_filed_transcript_cleaned(vault_root):
    events = []

    async def emit(ev):
        events.append(ev)

    async def never(pcm, rate):
        raise AssertionError("client mode")

    tf = TranscriptFile("c1")
    m = MeetingSession(RATE, never, tf, emit, client_stt=True, language="pt")
    m.start()
    await m.say("me", "o orçamento do próximo trimestre fecha na sexta", 0.0)  # arrives before what it copies
    await m.say("others", "o orçamento do próximo trimestre fecha na sexta", 0.5)
    await m.say("others", "[Música]", 1.0)
    await m.say("others", "Ой, Жованни", 2.0)
    await m.close()
    assert len(events) == 2 and tf.lines == 1
    assert "**Você:**" not in tf.body() and "**Outros:**" in tf.body()
    assert "**Você:**" in (vault_root / "meetings/c1/transcript.raw.md").read_text(encoding="utf-8")


async def test_server_stt_never_sees_noise(vault_root):
    async def stt(pcm, rate):
        raise AssertionError("noise reached the model")

    events = []

    async def emit(ev):
        events.append(ev)

    m = MeetingSession(RATE, stt, TranscriptFile("c2"), emit)
    m.start()
    rnd = random.Random(1)
    noise = _pcm(rnd.randint(-3000, 3000) for _ in range(RATE)) + bytes(RATE * 2)
    for i in range(0, len(noise), 640):
        await m.push("others", noise[i : i + 640])
    await m.close()
    assert events == []
