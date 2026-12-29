"""Bus events → the gateway's push bodies: ids, tool name and outcome only."""

from nexus_platform_worker.push_events import TurnEvents


def test_turn_lifecycle_throttles_tools_and_never_carries_content() -> None:
    sent: list[dict] = []
    now = [100.0]
    follower = TurnEvents(sent.append, lambda _sid: "bot1", clock=lambda: now[0])
    follower.handle("s", "turn_started", {"message": "segredo"})
    follower.handle("s", "tool_exec_start", {"name": "vault_read", "args": {"path": "x"}})
    now[0] += 1
    follower.handle("s", "tool_exec_start", {"name": "terminal"})  # throttled
    follower.handle("s", "user_request", {"prompt": "apagar tudo?"})
    follower.handle("s", "user_request_answered", {})
    follower.handle("s", "turn_settled", {})

    assert [e["kind"] for e in sent] == ["started", "tool", "needs_input", "resumed", "finished"]
    assert sent[1]["tool"] == "vault_read"
    assert sent[-1]["outcome"] == "ok"
    for event in sent:
        assert set(event) <= {"kind", "session_id", "bot_id", "tool", "outcome"}


def test_outcome_follows_the_error_and_stray_answers_are_ignored() -> None:
    sent: list[dict] = []
    follower = TurnEvents(sent.append, lambda _sid: "")
    follower.handle("s", "user_request_answered", {})
    assert sent == []
    follower.handle("s", "error", {"reason": "cancelled"})
    follower.handle("s", "turn_settled", {})
    follower.handle("t", "error", {"reason": "llm_error", "detail": "x"})
    follower.handle("t", "turn_settled", {})
    assert [e["outcome"] for e in sent] == ["cancelled", "error"]
