"""Real SSE frames for the iOS app's decoder tests.

The fixture is committed; this test fails when the server's wire format moves.
Regenerate with ``UPDATE_IOS_FIXTURE=1`` and adjust the Swift decoder.
"""

import os
from pathlib import Path

from platform_core.server.routes._streaming import TurnAccumulator

FIXTURE = Path(__file__).parents[2] / "ios/NexusTests/Fixtures/turn-stream.sse"

EVENTS = [
    {"type": "turn_bot", "session_id": "s1", "bot": {"id": "p1", "name": "Ops", "slug": "ops"}},
    {"type": "routing_hint", "tier": "fast", "domain": "code", "source": "gateway", "reasoning": "low"},
    {"type": "thinking", "text": "pensando"},
    {"type": "delta", "text": "Olá "},
    {"type": "tool_exec_start", "name": "vault_read", "args": {"path": "a.md"}, "call_id": "c1"},
    {"type": "tool_exec_result", "name": "vault_read", "result_preview": "ok", "call_id": "c1"},
    {"type": "reconnecting", "attempt": 1, "max_attempts": 3, "delay_seconds": 2, "reason": "timeout"},
    {"type": "paused_for_cooldown", "retry_after": "", "estimated_seconds": 60, "reason": "rate_limit"},
    {"type": "user_enqueued", "qid": "q1", "session_id": "s1", "text": "depois"},
    {"type": "user_injected", "qid": "q1", "session_id": "s1", "text": "depois"},
    {"type": "queue_removed", "qid": "q2", "session_id": "s1", "reason": "user"},
    {"type": "delta", "text": "mundo"},
    {"type": "limit_reached", "iterations": 32},
    {"type": "error", "detail": "falhou", "reason": "upstream", "retryable": True},
    {"type": "done", "session_id": "s1", "reply": "Olá mundo", "iterations": 2,
     "usage": {"model": "m1", "input_tokens": 3, "output_tokens": 4}},
    {"type": "turn_settled", "session_id": "s1"},
]


def test_fixture_matches_server_frames() -> None:
    acc = TurnAccumulator()
    body = "".join(frame for event in EVENTS for frame in acc.process_event(dict(event)))
    if os.environ.get("UPDATE_IOS_FIXTURE"):
        FIXTURE.write_text(body, encoding="utf-8")
    assert FIXTURE.read_text(encoding="utf-8") == body
