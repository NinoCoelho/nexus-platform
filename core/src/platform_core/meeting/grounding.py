# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Is a card's ``evidence`` really something that was said? Tolerant: case, accents and punctuation do not count, and a
quote that is not verbatim still passes when at least 80% of its words are there (a dropped word, another inflection)."""

from __future__ import annotations

import re
import unicodedata

MIN_SHARE = 0.8
LOOKBACK_LINES = 20  # models sometimes quote the line just before the new ones
_PREFIX = re.compile(r"^(\(nota do usuário\)\s*|[^:\n]{1,30}:\s+)")


def _norm(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text or "")
    plain = "".join(c for c in plain if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", plain).split())


class Grounding:
    def __init__(self, lines: list[str]) -> None:
        # speaker labels go away so a quote may run across two lines
        self._text = f" {_norm(' '.join(_PREFIX.sub('', ln) for ln in lines))} "
        self._words = set(self._text.split())

    def supports(self, evidence: str) -> bool:
        e = _norm(evidence)
        if not e:
            return False
        if f" {e} " in self._text:
            return True
        words = e.split()
        return sum(w in self._words for w in words) / len(words) >= MIN_SHARE


def cited(claimed: object, body: str, files: list[str]) -> list[str]:
    """The reference files a card really rests on: those it claims (or names in its text) AND that were retrieved."""
    names = claimed if isinstance(claimed, list) else [claimed]
    said = {str(n).strip().strip("[]").casefold() for n in names if isinstance(n, str) and n.strip()}
    low = body.casefold()
    out = []
    for path in files:
        base = path.rsplit("/", 1)[-1].casefold()
        # every past meeting's report is called note.md: only the full path tells them apart
        short = base != "note.md" and (base in said or base.removesuffix(".md") in said or base in low)
        if (path.casefold() in said or path.casefold() in low or short) and path not in out:
            out.append(path)
    return out[:4]
