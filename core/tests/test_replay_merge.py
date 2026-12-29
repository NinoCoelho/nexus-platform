"""Replay buffer: consecutive text chunks share one entry."""

from platform_core.server.events import SessionEvent
from platform_core.server.session_store import SessionStore


async def test_text_chunks_merge_and_long_turns_keep_their_beginning(tmp_path) -> None:
    store = SessionStore(db_path=tmp_path / "s.sqlite")
    first = SessionEvent(kind="delta", data={"type": "delta", "text": "a"})
    store.publish("s", SessionEvent(kind="tool_exec_start", data={"name": "x"}))
    store.publish("s", first)
    for _ in range(2000):
        store.publish("s", SessionEvent(kind="delta", data={"type": "delta", "text": "b"}))
    store.publish("s", SessionEvent(kind="thinking", data={"type": "thinking", "text": "c"}))

    events = [ev for _, ev in store._replay["s"]]
    assert [ev.kind for ev in events] == ["tool_exec_start", "delta", "thinking"]
    assert events[1].data["text"] == "a" + "b" * 2000
    assert first.data["text"] == "a"  # delivered events are never mutated
