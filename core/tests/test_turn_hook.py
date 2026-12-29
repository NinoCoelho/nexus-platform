"""The bus tells a follower about turn milestones, not about every token."""

from platform_core.server.events import SessionEvent
from platform_core.server.session_store import SessionStore


async def test_turn_hook_sees_milestones_only_and_cannot_break_publish(tmp_path) -> None:
    store = SessionStore(db_path=tmp_path / "s.sqlite")
    seen: list[str] = []

    def hook(_sid: str, kind: str, _data: dict) -> None:
        seen.append(kind)
        raise RuntimeError("boom")

    store.turn_hook = hook
    for kind in ("turn_started", "delta", "tool_exec_start", "tool_exec_result", "turn_settled"):
        store.publish("s", SessionEvent(kind=kind, data={}))
    assert seen == ["turn_started", "tool_exec_start", "turn_settled"]
