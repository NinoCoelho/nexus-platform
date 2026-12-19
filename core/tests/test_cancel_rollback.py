# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Cancel-with-rollback (``POST /chat/{sid}/cancel?rollback=true``).

The empty-retry banner's "Cancelar" flow: the user's message must leave
the transcript entirely so a resend doesn't duplicate it. Ordering is the
subtle part — the cancelled-status persist lands FIRST (crash-safety
invariant: a cancelled turn is still persisted), and only then does the
runner rewrite history back to the pre-turn prefix and publish
``turn_rolled_back``.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from platform_core.server.services.chat_turn_runner import ChatTurnRunner


class _RollbackStore:
    """Records every persistence call in order, so the test can pin the
    persist-then-rewrite sequence."""

    def __init__(self) -> None:
        self._trace_suppressed: set[str] = set()
        self.ops: list[tuple[str, Any]] = []

    def publish(self, _sid: str, event: Any) -> None:
        self.ops.append(("publish", getattr(event, "kind", None)))

    def replace_history(self, _sid: str, history: list[Any], **_kw: Any) -> None:
        self.ops.append(("replace_history", list(history)))

    def persist_partial_turn(self, session_id: str, **kwargs: Any) -> None:
        self.ops.append(("persist_partial_turn", {"session_id": session_id, **kwargs}))

    def get(self, _sid: str) -> None:
        return None


async def _cancelled_stream(*_a: Any, **_k: Any) -> Any:
    """Async generator that dies with CancelledError on first anext — the
    shape the real stream has when ``runner.cancel()`` lands mid-turn."""
    raise asyncio.CancelledError()
    yield {}  # pragma: no cover — makes this an async generator


def _make_runner(store: _RollbackStore, pre_turn: list[Any]) -> ChatTurnRunner:
    return ChatTurnRunner(
        agent=SimpleNamespace(run_turn_stream=_cancelled_stream),  # type: ignore[arg-type]
        store=store,  # type: ignore[arg-type]
        session_id="s_rb",
        message="oi",
        context="",
        model_id="",
        pre_turn_history=pre_turn,
        attachment_parts=None,
        resume_working_messages=None,
        tracker=SimpleNamespace(done=lambda *a, **k: None),  # type: ignore[arg-type]
        turn_job_id="job",
        publish_job_event=None,
    )


async def test_cancel_with_rollback_rewrites_history() -> None:
    pre_turn: list[Any] = [{"role": "user", "content": "older"}]
    store = _RollbackStore()
    runner = _make_runner(store, pre_turn)
    runner._rollback_requested = True

    task = runner.start()
    await task

    ops = [op for op, _payload in store.ops]
    # Cancelled-status persist FIRST (crash safety), rewrite back to the
    # pre-turn prefix SECOND.
    assert "persist_partial_turn" in ops
    assert "replace_history" in ops
    assert ops.index("persist_partial_turn") < ops.index("replace_history")

    partial = next(p for op, p in store.ops if op == "persist_partial_turn")
    assert partial["status_note"] == "cancelled"

    replacement = next(p for op, p in store.ops if op == "replace_history")
    assert replacement == pre_turn, "history must return to the pre-turn prefix"

    kinds = [k for op, k in store.ops if op == "publish"]
    assert "turn_rolled_back" in kinds
    assert "turn_settled" in kinds


async def test_plain_cancel_keeps_turn_history() -> None:
    """Without the rollback flag (plain Stop), the cancelled partial stays
    persisted — the existing transcript behavior is untouched."""
    pre_turn: list[Any] = [{"role": "user", "content": "older"}]
    store = _RollbackStore()
    runner = _make_runner(store, pre_turn)

    task = runner.start()
    await task

    ops = [op for op, _payload in store.ops]
    assert "persist_partial_turn" in ops
    assert "replace_history" not in ops
    assert "turn_rolled_back" not in [k for op, k in store.ops if op == "publish"]
