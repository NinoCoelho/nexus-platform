# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Turn a stream of LLM text deltas into speakable sentences.

TTS should start on the first sentence, not after the whole reply. Markdown that
would be read aloud as symbols is stripped.
"""

from __future__ import annotations

import re

_END = re.compile(r"(?<=[.!?…])\s+|\n{2,}")
_CLAUSE = re.compile(r"(?<=[,;:])\s+")
_FIRST_CLAUSE_CHARS = 28  # first chunk may end at a comma: starts speaking sooner
_MIN_CHARS = 12  # don't emit "Ok." alone as a chunk unless the stream ends


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s{0,3}(#{1,6}|[-*+]|>)\s+", "", text, flags=re.M)
    text = re.sub(r"[*_~]{1,3}", "", text)
    return re.sub(r"\s+", " ", text).strip()


class SentenceChunker:
    def __init__(self) -> None:
        self._buf = ""
        self._first = True

    def feed(self, delta: str) -> list[str]:
        self._buf += delta
        out: list[str] = []
        while True:
            m = _END.search(self._buf)
            if self._first:
                c = _CLAUSE.search(self._buf, _FIRST_CLAUSE_CHARS)
                if c and (not m or c.start() < m.start()):
                    m = c
            if not m:
                break
            head, tail = self._buf[: m.start()], self._buf[m.end() :]
            if len(head) < _MIN_CHARS and tail:
                # too short: keep accumulating with the next sentence
                m2 = _END.search(self._buf, m.end())
                if not m2:
                    break
                head, tail = self._buf[: m2.start()], self._buf[m2.end() :]
            self._buf = tail
            sentence = clean_for_speech(head)
            if sentence:
                out.append(sentence)
                self._first = False
        return out

    def flush(self) -> list[str]:
        rest = clean_for_speech(self._buf)
        self._buf = ""
        return [rest] if rest else []
