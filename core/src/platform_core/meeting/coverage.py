# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""What can be measured or said about a transcript without a model (ported from Nexus Meeting Notes).

``coverage`` is the share of the transcript's salient terms (figures, proper nouns, keywords) that a report carries;
``extractive`` is the report of last resort: timeline, keywords and the user's own notes, deterministic.
"""

from __future__ import annotations

import math
import re
from collections import Counter

_LINE = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]\s*(.*)$")
_SPEAKER = re.compile(r"^\*\*[^*]+?:\*\*\s*")
_NOTE = re.compile(r"^>\s*\*\*([^*]+)\*\*\s*(.*)$")
_STOP = frozenset(
    "about because before could doing going never other really should still their there these thing think those through "
    "would actually também então porque assim pessoal aquilo fazer vamos gente quando porém ainda sobre entre depois antes "
    "estava estamos alguma algum coisa essas esses isso você nosso nossa muito".split()
)
_BUCKET_S = 300


def lines(transcript: str) -> list[tuple[int, str]]:
    """``(seconds, rest)`` of every timestamped line."""
    out = []
    for raw in transcript.splitlines():
        m = _LINE.match(raw)
        if m and m[4].strip():
            out.append((int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]), m[4].strip()))
    return out


def speech(transcript: str) -> list[tuple[int, str]]:
    """``(seconds, words said)``: no speaker, no notes or markers."""
    return [(t, _SPEAKER.sub("", rest)) for t, rest in lines(transcript) if not rest.startswith(">")]


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _keywords(text: str, df: Counter, total: int, n: int) -> list[str]:
    tf = Counter(w for w in _words(text) if len(w) >= 6 and w not in _STOP)
    score = {w: c * (1 + math.log(total / max(df[w], 1))) for w, c in tf.items()}
    return sorted(score, key=lambda w: (-score[w], w))[:n]


def _top(items: list[str], n: int = 6) -> list[str]:
    c = Counter(items)
    return sorted(c, key=lambda w: (-c[w], w))[:n]


def _proper(said: list[str]) -> list[str]:
    out = []
    for text in said:
        start = True
        for w in text.split():
            clean = w.strip(".,;:!?()\"'“”")
            if not start and len(clean) > 2 and clean[0].isupper():
                out.append(clean.lower())
            start = w.endswith((".", "!", "?", ":"))
    return out


def coverage(chunks: list[str], report: str) -> float:
    """Share (0..1) of the salient terms of the transcript chunks found in ``report``."""
    said = [[s for _, s in speech(c)] for c in chunks]
    bodies = ["\n".join(s) for s in said]
    df = Counter(w for b in bodies for w in {w for w in _words(b) if len(w) >= 6})
    note, total, found = report.lower(), 0, 0
    for lines_said, body in zip(said, bodies, strict=True):
        terms = set(_top([w for w in _words(body) if len(w) >= 2 and any(ch.isdigit() for ch in w)]))
        terms |= set(_top(_proper(lines_said)))
        terms |= set(_keywords(body, df, max(len(chunks), 1), 6))
        total += len(terms)
        found += sum(t in note for t in terms)
    return found / total if total else 1.0


def _clip(text: str, n: int) -> str:
    text = " ".join(text.replace("**", "").split())
    return text if len(text) <= n else text[:n].rstrip() + "…"


def _hm(seconds: int) -> str:
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}"


def extractive(transcript: str) -> str:
    """The report without a model (Portuguese, like the default template)."""
    said = speech(transcript)
    yours = []
    for t, rest in lines(transcript):
        m = _NOTE.match(rest)
        if m and m[2].strip():
            yours.append(f"- {_hm(t)} {m[1].strip()}: {_clip(m[2], 400)}")
    groups: dict[int, list[str]] = {}
    for t, text in said:
        groups.setdefault(t // _BUCKET_S, []).append(text)
    df = Counter(w for g in groups.values() for w in {w for w in _words(" ".join(g)) if len(w) >= 6})
    out = [
        "> Este relatório foi montado **sem IA**, porque o modelo não conseguiu escrevê-lo. Peça para refazer o relatório "
        "e tentar de novo.",
        "",
        "## Resumo",
        f"{(said[-1][0] if said else 0) // 60} min · {len(said)} falas",
        "",
        "## Linha do tempo",
    ]
    for i, texts in sorted(groups.items()):
        kws = _keywords(" ".join(texts), df, len(groups), 5)
        head = f"- **{_hm(i * _BUCKET_S)}–{_hm((i + 1) * _BUCKET_S)}** ({len(texts)} falas)"
        out.append(head + (f" — palavras-chave: {', '.join(kws)}" if kws else ""))
        out.append(f"  - {_clip(texts[0], 140)}")
        if len(texts) > 1:
            out.append(f"  - {_clip(texts[-1], 140)}")
    if yours:
        out += ["", "## Suas notas e marcadores", *yours]
    return "\n".join(out)
