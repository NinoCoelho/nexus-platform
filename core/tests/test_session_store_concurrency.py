"""SessionStore shares one SQLite connection between threads (``asyncio.to_thread``).

Regression for "Error 500" when opening a chat: two threads running the same SELECT raised
``sqlite3.InterfaceError: bad parameter or other API misuse``, or silently got fewer rows.
"""

from __future__ import annotations

import threading
import time

import pytest

from platform_core.agent.llm import ChatMessage, Role
from platform_core.server.session_store import SessionStore

N = 30


def _history(tag: str) -> list[ChatMessage]:
    return [ChatMessage(role=Role.USER if i % 2 == 0 else Role.ASSISTANT, content=f"{tag}-{i}") for i in range(N)]


def test_reads_stay_complete_while_history_is_rewritten(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    sid = store.create().id
    store.replace_history(sid, _history("a"))
    for seq in range(10):
        store.set_pinned(sid, seq, True)
        store.set_feedback(sid, seq, "up")
    stop = threading.Event()
    errors: list[str] = []

    def loop(fn):
        while not stop.is_set():
            try:
                fn()
            except Exception as e:  # noqa: BLE001 — the test reports any failure
                errors.append(repr(e))

    def read():
        session = store.get(sid)
        if session is None:
            errors.append("session vanished")
            return
        tags = {str(m.content).split("-")[0] for m in session.history}
        if len(session.history) != N or len(tags) != 1:
            errors.append(f"partial history: {len(session.history)} messages, versions {tags}")
        if len(store.get_pinned_set(sid)) != 10:
            errors.append("partial pins")
        if len(store.get_feedback_map(sid)) != 10:
            errors.append("partial feedback")

    versions = iter(range(10**9))

    def write():
        store.replace_history(sid, _history(f"v{next(versions)}"))

    def other_write():  # its commit must not publish half of `write`
        store.set_pinned(sid, 3, True)

    threads = [threading.Thread(target=loop, args=(f,)) for f in (read, read, read, read, write, other_write)]
    for t in threads:
        t.start()
    time.sleep(2)
    stop.set()
    for t in threads:
        t.join()
    assert errors == [], (len(errors), errors[:3])


def test_failed_rewrite_keeps_the_previous_history(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "sessions.sqlite")
    sid = store.create().id
    store.replace_history(sid, _history("a"))
    calls = iter(range(100))
    original = store._loom._serialize_content

    def broken(content):
        if next(calls) == 5:
            raise ValueError("boom")
        return original(content)

    monkeypatch.setattr(store._loom, "_serialize_content", broken)
    with pytest.raises(ValueError, match="boom"):
        store.replace_history(sid, _history("b"))
    store.set_pinned(sid, 0, True)  # the next commit must not make the half-done rewrite permanent
    assert [m.content for m in store.get(sid).history] == [f"a-{i}" for i in range(N)]
