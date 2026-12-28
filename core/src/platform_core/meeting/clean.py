# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Transcript cleanup: Whisper hallucinations over silence/noise, the microphone re-recording the speakers, junk.

Three stages, all pure: :func:`has_speech` (audio, before the server's speech-to-text), :class:`LiveFilter` (each
text as it arrives, whoever transcribed it) and :func:`clean_text` (the whole file at the end, which also sees
echoes that arrived out of order and bursts of noise). Only spoken lines are ever removed.
"""

from __future__ import annotations

import array
import math
import re
from collections import Counter, deque

# ── words ────────────────────────────────────────────────────────────────

_EDGES = re.compile(r"^[\W_]+|[\W_]+$")


def _words(text: str) -> list[str]:
    return [w for w in (_EDGES.sub("", t).lower() for t in text.split()) if w]


# ── text ─────────────────────────────────────────────────────────────────

_JUNK = {"", ".", "...", "obrigado.", "obrigada.", "thank you.", "thanks for watching!", "legendas pela comunidade amara.org"}
# Interjections Whisper produces over silence (EN/PT/ES). "sim"/"yes" are deliberately not here: they are answers.
_FILLERS = frozenset(
    "okay ok oh ah uh um umm hmm hm mm mmm mhm huh eh ha haha you peace bye disculpe disculpa ahn aham uhum hum ué "
    "ahh ohh uhh oi tchau gracias".split()
)
# Subtitle credits and stock phrases from Whisper's training data.
_STOCK = (
    "amara.org", "subtitles by", "subtitled by", "legendas pela", "legendas por", "legendado por", "subtítulos por",
    "sous-titres", "thanks for watching", "thank you for watching", "obrigado por assistir", "gracias por ver",
    "inscreva-se", "www.",
)
_TAG = re.compile(r"\*[^*]*(?:\*|$)|\[[^\]]*(?:\]|$)|\([^)]*(?:\)|$)")
_MAX_CHARS_PER_S = 25.0


def is_noise_text(text: str) -> bool:
    """Never speech, whatever surrounds it: a stock junk line, or only tags (``[Music]``, ``*thud*``)."""
    t = text.strip()
    if t.lower() in _JUNK:
        return True
    rest, tags = _TAG.subn("", t)
    return bool(tags) and not any(c.isalnum() for c in rest)


def is_filler(text: str) -> bool:
    w = _words(text)
    return 0 < len(w) <= 2 and all(x in _FILLERS for x in w)


_SCRIPTS = (
    ("latin", 0x41, 0x24F), ("latin", 0x1E00, 0x1EFF), ("greek", 0x370, 0x3FF), ("greek", 0x1F00, 0x1FFF),
    ("cyrillic", 0x400, 0x52F), ("hebrew", 0x590, 0x5FF), ("arabic", 0x600, 0x6FF), ("arabic", 0x750, 0x77F),
    ("devanagari", 0x900, 0x97F), ("thai", 0xE00, 0xE7F), ("cjk", 0x3040, 0x30FF), ("cjk", 0x4E00, 0x9FFF),
    ("cjk", 0xAC00, 0xD7AF),
)
_LANG_SCRIPT = {
    lang: script
    for script, langs in (
        ("cyrillic", "ru uk bg sr be mk kk mn tg ky"), ("greek", "el"), ("arabic", "ar fa ur ps sd ug"),
        ("hebrew", "he yi"), ("cjk", "zh ja ko yue"), ("devanagari", "hi mr ne sa bn"), ("thai", "th"),
    )
    for lang in langs.split()
}


def _foreign_alphabet(text: str, lang: str) -> bool:
    """Most letters are not in the alphabet the meeting's language is written in."""
    expect = _LANG_SCRIPT.get(re.split(r"[-_]", lang.strip().lower())[0], "latin")
    found = [next((s for s, a, b in _SCRIPTS if a <= ord(c) <= b), "other") for c in text if c.isalpha()]
    return bool(found) and sum(s != expect for s in found) > len(found) / 2


def _loops(text: str) -> bool:
    """Some 3 words repeated 4+ times, or very few distinct words in a long text."""
    w = _words(text)
    if len(w) < 8:
        return False
    return max(Counter(zip(w, w[1:], w[2:], strict=False)).values()) >= 4 or len(set(w)) < len(w) * 0.3


def is_hallucination(text: str, lang: str | None = None, duration: float | None = None) -> bool:
    """Almost certainly not speech. ``lang`` only when the meeting's language is known; ``duration`` in seconds only
    when the audio was seen here."""
    t = text.strip()
    if is_noise_text(t) or is_filler(t):
        return True
    if lang and _foreign_alphabet(t, lang):
        return True
    if duration is not None and len(t) > _MAX_CHARS_PER_S * max(1.0, duration) + 20:
        return True
    if _loops(t):
        return True
    return len(t) < 70 and any(s in t.lower() for s in _STOCK)


# ── audio ────────────────────────────────────────────────────────────────

_MIN_RMS = 60.0  # about -55 dBFS
_ZCR_MIN, _ZCR_MAX = 0.012, 0.20  # per sample at 16 kHz: below is hum/rumble, above is hiss
_MIN_VOICED_FRAMES = 5
_MIN_VOICED_SHARE = 0.10
_MIN_LEVEL_VARIATION = 0.12  # speech rises and falls with syllables; a fan or a tone does not


def has_speech(pcm: bytes, rate: int = 16000) -> bool:
    """Are there voiced, speech-like 30 ms frames? Whisper turns silence, hiss and hum into fluent text."""
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    size = rate * 30 // 1000
    frames = len(samples) // size
    levels = []
    for i in range(frames):
        f = samples[i * size : (i + 1) * size]
        level = math.sqrt(sum(s * s for s in f) / size)
        if level < _MIN_RMS:
            continue
        crossings = sum((a >= 0) != (b >= 0) for a, b in zip(f, f[1:], strict=False))
        if _ZCR_MIN <= crossings / size * rate / 16000 <= _ZCR_MAX:
            levels.append(level)
    voiced = len(levels)
    if voiced < _MIN_VOICED_FRAMES or voiced < frames * _MIN_VOICED_SHARE:
        return False
    if voiced < 12:
        return True
    mean = sum(levels) / voiced
    return math.sqrt(sum((x - mean) ** 2 for x in levels) / voiced) / mean >= _MIN_LEVEL_VARIATION


# ── echo ─────────────────────────────────────────────────────────────────

ECHO_WINDOW_S = 8
_ECHO_MIN_WORDS = 3
_ECHO_JACCARD = 0.6
_ECHO_CONTAINMENT = 0.8


def _is_copy(me: list[str], other: list[str]) -> bool:
    if len(me) < _ECHO_MIN_WORDS or not other:
        return False
    a, b = set(me), set(other)
    both = len(a & b)
    return both / len(a | b) >= _ECHO_JACCARD or both / len(a) >= _ECHO_CONTAINMENT


_REPEAT_LIMIT = 3


class LiveFilter:
    """Per-meeting memory for texts as they arrive. Channels are ``me`` (microphone) and ``others``."""

    def __init__(self) -> None:
        self._recent: dict[str, deque[str]] = {}
        self._others: deque[tuple[float, list[str]]] = deque(maxlen=64)

    def accept(self, channel: str, text: str, at: float, lang: str | None = None, duration: float | None = None) -> bool:
        if is_hallucination(text, lang, duration):
            return False
        words = _words(text)
        key = " ".join(words)
        recent = self._recent.setdefault(channel, deque(maxlen=_REPEAT_LIMIT + 1))
        if len(key) > 2 and recent.count(key) >= _REPEAT_LIMIT:
            return False
        recent.append(key)
        if channel == "others":
            self._others.append((at, words))
        elif any(abs(t - at) <= ECHO_WINDOW_S and _is_copy(words, o) for t, o in self._others):
            return False
        return True


# ── whole transcript ─────────────────────────────────────────────────────

_SPOKEN = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\] \*\*(Você|Outros):\*\* (.*)$")
_ISOLATION_S = 8  # a filler survives only this close to a real sentence
_RUN_MIN, _RUN_MAX_GAP_S = 3, 20  # this many very short lines in a row are noise
_SHORT_MAX_WORDS, _SHORT_MAX_CHARS = 2, 14
_MAX_PASSES = 4


def _junk_lines(spoken: list[tuple[int, int, str, str]]) -> set[int]:
    """Line numbers to drop. ``spoken`` = (line number, seconds, speaker, text), in time order."""
    junk = {i for i, _, _, t in spoken if is_noise_text(t)}
    talk = [s for i, s, _, t in spoken if i not in junk and not is_filler(t) and len(_words(t)) >= 3]
    junk |= {i for i, s, _, t in spoken if is_filler(t) and not any(abs(s - c) <= _ISOLATION_S for c in talk)}

    run: list[tuple[int, int]] = []
    for i, s, _, t in [x for x in spoken if x[0] not in junk] + [(-1, 0, "", "-" * (_SHORT_MAX_CHARS + 1))]:
        short = len(_words(t)) <= _SHORT_MAX_WORDS and len(t.strip()) <= _SHORT_MAX_CHARS
        if not short or (run and s - run[-1][1] > _RUN_MAX_GAP_S):
            if len(run) >= _RUN_MIN:
                junk.update(n for n, _ in run)
            run = []
        if short:
            run.append((i, s))

    others = [(s, _words(t)) for i, s, who, t in spoken if who == "Outros" and i not in junk]
    junk |= {
        i for i, s, who, t in spoken
        if who == "Você" and i not in junk and any(abs(o - s) <= ECHO_WINDOW_S and _is_copy(_words(t), w) for o, w in others)
    }
    return junk


def clean_text(content: str) -> tuple[str, int]:
    """Cleans a time-ordered transcript; returns it with the number of lines removed. Idempotent."""
    lines = content.split("\n")
    removed = 0
    for _ in range(_MAX_PASSES):  # removing lines can leave new bursts of short lines behind
        spoken = [
            (i, int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]), m[4], m[5])
            for i, m in ((i, _SPOKEN.match(ln)) for i, ln in enumerate(lines))
            if m
        ]
        junk = _junk_lines(spoken)
        if not junk:
            break
        removed += len(junk)
        lines = [ln for i, ln in enumerate(lines) if i not in junk]
    return "\n".join(lines), removed
