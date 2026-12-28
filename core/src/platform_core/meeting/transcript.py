# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The meeting's transcript file in the vault: ``meetings/<id>/transcript.md``.

Lines are appended straight to disk as they arrive (a vault ``write_file`` per sentence would re-index and
record history every few seconds); on close the whole file goes through ``vault.write_file`` once, so
search/index/history see it exactly like any other note.
"""

from __future__ import annotations

import datetime as _dt
import re
import threading

from .. import vault
from .clean import clean_text

CHANNEL_LABEL = {"me": "Você", "others": "Outros"}


def new_meeting_id(now: _dt.datetime | None = None) -> str:
    """``YYYY-MM-DD-HHMM``, with a suffix when a meeting of that minute already exists (never write over one)."""
    base = (now or _dt.datetime.now()).strftime("%Y-%m-%d-%H%M")
    candidate, n = base, 1
    while vault.resolve_path(f"meetings/{candidate}").exists():
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def _clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class TranscriptFile:
    def __init__(self, meeting_id: str, title: str = "", started: _dt.datetime | None = None) -> None:
        if not re.fullmatch(r"[0-9A-Za-z_-]{1,64}", meeting_id):
            raise ValueError("bad meeting id")
        self.meeting_id = meeting_id
        self.folder = f"meetings/{meeting_id}"
        self.rel = f"{self.folder}/transcript.md"
        self._lock = threading.Lock()
        self._lines = 0
        started = started or _dt.datetime.now()
        vault.assert_vault_writable(self.rel)
        self._path = vault.resolve_path(self.rel)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        head = (
            "---\ntype: meeting-transcript\n"
            f"meeting: {meeting_id}\nstarted: {started.isoformat(timespec='seconds')}\n"
            f"title: {_one_line(title)[:120] or 'Reunião'}\n---\n\n# Transcrição\n\n"
        )
        self._path.write_text(head, encoding="utf-8")

    @property
    def lines(self) -> int:
        return self._lines

    def _append(self, text: str) -> None:
        with self._lock, self._path.open("a", encoding="utf-8") as f:
            f.write(text + "\n")
            self._lines += 1

    def say(self, channel: str, text: str, at: float) -> str:
        """A spoken sentence. Returns the speaker label shown in the file."""
        who = CHANNEL_LABEL.get(channel, channel)
        self._append(f"[{_clock(at)}] **{who}:** {_one_line(text)}")
        return who

    def note(self, kind: str, text: str, at: float, label: str = "") -> None:
        """Something the user added by hand: typed text, a capture of a window, a bookmark."""
        tag = {"text": "Você escreveu", "capture": "Captura", "mark": "Marcador"}.get(kind, kind)
        if label:
            tag = f"{tag}: {_one_line(label)[:80]}"
        body = _one_line(text)[:4000]
        self._append(f"[{_clock(at)}] > **{tag}**{(' ' + body) if body else ''}")

    @staticmethod
    def _ordered(content: str) -> str:
        """Lines arrive in the order speech-to-text finished (and notes the moment they were typed); the filed
        transcript reads in the order things were SAID. Stable, so equal timestamps keep their arrival order."""
        head, sep, body = content.partition("# Transcrição\n\n")
        if not sep:
            return content
        lines = [ln for ln in body.split("\n") if ln]
        lines.sort(key=lambda ln: ln[1:9] if ln[:1] == "[" and ln[9:10] == "]" else "99:99:99")
        return head + sep + "\n".join(lines) + "\n"

    def body(self) -> str:
        """The transcript as filed (in the order things were said), without the front matter."""
        try:
            content = self._ordered(self._path.read_text(encoding="utf-8"))
        except OSError:
            return ""
        return content.partition("# Transcrição\n\n")[2].strip()

    def close(self) -> None:
        """Hands the finished file to the vault (index, graph, history) in one write."""
        try:
            content = self._ordered(self._path.read_text(encoding="utf-8"))
            cleaned, removed = clean_text(content)
            if removed:  # what was taken out stays recoverable next to the transcript
                self._path.with_name("transcript.raw.md").write_text(content, encoding="utf-8")
                self._lines -= removed
            vault.write_file(self.rel, cleaned)
        except Exception:  # noqa: BLE001 — the file is already on disk; indexing is best effort
            import logging

            logging.getLogger(__name__).warning("meeting: final vault write failed", exc_info=True)
