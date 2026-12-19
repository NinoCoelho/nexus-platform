# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Silent retry for zero-output turns (``empty_response`` recovery).

Background: every logged ``empty_response`` incident in the daemon log
traced to a local OpenAI-compat server (mlx ``Inkling-2-Mini-MLX-8bit``)
ending the turn with ``stop`` and not a single delta — five incidents
between Nov 29 and Dec 3 alone, plus 319 failed summarization calls on the
same server. The empty branch used to surface the error and persist an
``[empty_response]`` stamp immediately.

Now the loop silently retries once (``[agent].empty_retry_max``), emitting
a ``retry`` event so a UI can show a cancellable "retrying" notice. An
overflow-shaped empty (history near the window) never retries — replaying
identical tokens cannot fix a window problem, and the error/stamp below is
what drives the overflow actions and the Retry UI.

Mirrors ``tests_nexus/test_loom_auto_retry.py``'s stub-``run_turn_stream``
harness against the platform_core tree.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from platform_core.agent.llm import (
    ChatResponse,
    LLMProvider,
    StopReason,
    StreamEvent,
)
from platform_core.agent.loop import Agent
from platform_core.skills.registry import SkillRegistry


class _NoopProvider(LLMProvider):
    async def chat(self, messages, *, tools=None, model=None, max_tokens=None) -> ChatResponse:
        return ChatResponse(content="", stop_reason=StopReason.STOP)

    async def chat_stream(
        self, messages, *, tools=None, model=None, max_tokens=None,
    ) -> AsyncIterator[StreamEvent]:
        if False:
            yield {}  # pragma: no cover

    async def aclose(self) -> None:
        pass


def _empty_done() -> dict[str, Any]:
    """The exact failure shape from the daemon log: ``stop`` with zero
    output and zero reported usage."""
    return {
        "type": "done",
        "stop_reason": "stop",
        "model": "test/model",
        "iterations": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "tool_calls": 0,
    }


def _make_agent(tmp_path: Path) -> Agent:
    return Agent(
        provider=_NoopProvider(),
        registry=SkillRegistry(tmp_path / "skills"),
    )


async def test_empty_turn_retries_and_recovers(tmp_path: Path) -> None:
    """First call returns ``stop`` with no deltas → the loop silently
    retries; the second call's reply flows through and no error surfaces."""
    agent = _make_agent(tmp_path)

    invocations: list[list[Any]] = []

    async def _fake_loom_stream(messages, *, model_id=None):  # type: ignore[no-untyped-def]
        invocations.append([m.model_dump() for m in messages])
        if len(invocations) == 1:
            yield _empty_done()
            return
        yield {"type": "content_delta", "delta": "hello"}
        yield {
            "type": "done",
            "stop_reason": "stop",
            "model": "test/model",
            "iterations": 1,
            "input_tokens": 10,
            "output_tokens": 5,
            "tool_calls": 0,
        }

    agent._loom.run_turn_stream = _fake_loom_stream  # type: ignore[attr-defined]

    events: list[dict[str, Any]] = []
    async for ev in agent.run_turn_stream(
        "oi",
        history=None,
        context=None,
        session_id="s_er_ok",
        model_id="test/model",
    ):
        events.append(ev)

    # The stub was invoked twice — the silent retry happened.
    assert len(invocations) == 2, (
        f"expected 2 loom invocations (initial + retry), got {len(invocations)}"
    )

    kinds = [e.get("type") for e in events]
    assert "retry" in kinds, f"expected a retry event, got {kinds}"
    retry_ev = next(e for e in events if e.get("type") == "retry")
    assert retry_ev["reason"] == "empty_response"
    assert retry_ev["attempt"] == 1

    # The recovery is invisible: no error, and the real reply arrives.
    assert "error" not in kinds
    done_ev = next(e for e in events if e.get("type") == "done")
    assert done_ev["reply"] == "hello"


async def test_empty_turn_retry_exhausted_surfaces_error(tmp_path: Path) -> None:
    """When the retry also comes back empty, the existing contract holds:
    a retryable ``empty_response`` error is surfaced (and the caller
    persists the ``[empty_response]`` stamp from it)."""
    agent = _make_agent(tmp_path)

    invocations: list[list[Any]] = []

    async def _fake_loom_stream(messages, *, model_id=None):  # type: ignore[no-untyped-def]
        invocations.append([m.model_dump() for m in messages])
        yield _empty_done()

    agent._loom.run_turn_stream = _fake_loom_stream  # type: ignore[attr-defined]

    events: list[dict[str, Any]] = []
    async for ev in agent.run_turn_stream(
        "oi",
        history=None,
        context=None,
        session_id="s_er_exhausted",
        model_id="test/model",
    ):
        events.append(ev)

    assert len(invocations) == 2, "exactly one silent retry must happen"
    retries = [e for e in events if e.get("type") == "retry"]
    assert len(retries) == 1, "the retry event fires once, not per attempt"
    errors = [e for e in events if e.get("type") == "error"]
    assert errors and errors[0].get("reason") == "empty_response"
    assert errors[0].get("retryable") is True


async def test_overflow_shaped_empty_does_not_retry(tmp_path: Path) -> None:
    """An empty reply with the history near the window is an overflow
    symptom: replaying identical tokens cannot fix it, so no retry runs —
    the error carries the overflow actions instead."""
    agent = _make_agent(tmp_path)

    st = await agent._prepare_stream_turn(
        "oi",
        history=None,
        session_id="s_er_overflow",
        model_id="test/model",
        attachments=None,
        resume_working_messages=None,
    )
    # 1-token window: any estimated input over 0 tokens is "likely overflow".
    st.ctx_window = 1

    async def _never_called(messages, *, model_id=None):  # type: ignore[no-untyped-def]
        raise AssertionError("retry must not restart the loom stream")
        yield {}  # pragma: no cover

    agent._loom.run_turn_stream = _never_called  # type: ignore[attr-defined]

    events = [
        ev
        async for ev in agent._handle_done_event(
            st,
            {
                "type": "done",
                "stop_reason": "stop",
                "model": "test/model",
                "iterations": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "tool_calls": 0,
            },
        )
    ]

    kinds = [e.get("type") for e in events]
    assert "retry" not in kinds
    errors = [e for e in events if e.get("type") == "error"]
    assert errors and errors[0].get("reason") == "empty_response"
    assert errors[0].get("likely_cause") == "context_overflow"


async def test_empty_retry_disabled_by_config(tmp_path: Path) -> None:
    """``[agent].empty_retry_max = 0`` restores the old behavior: the first
    empty turn surfaces the error immediately."""
    agent = Agent(
        provider=_NoopProvider(),
        registry=SkillRegistry(tmp_path / "skills"),
        nexus_cfg=SimpleNamespace(
            agent=SimpleNamespace(empty_retry_max=0),
            search=None,
            scrape=None,
            browser=None,
        ),
    )

    invocations: list[list[Any]] = []

    async def _fake_loom_stream(messages, *, model_id=None):  # type: ignore[no-untyped-def]
        invocations.append([m.model_dump() for m in messages])
        yield _empty_done()

    agent._loom.run_turn_stream = _fake_loom_stream  # type: ignore[attr-defined]

    events: list[dict[str, Any]] = []
    async for ev in agent.run_turn_stream(
        "oi",
        history=None,
        context=None,
        session_id="s_er_disabled",
        model_id="test/model",
    ):
        events.append(ev)

    assert len(invocations) == 1, "budget 0 must not retry"
    assert not [e for e in events if e.get("type") == "retry"]
    errors = [e for e in events if e.get("type") == "error"]
    assert errors and errors[0].get("reason") == "empty_response"


async def test_restart_logs_unanswered_tool_calls(tmp_path: Path, caplog) -> None:
    """A restart that has to fabricate a tool result must say so in the log."""
    import logging

    import loom.types as lt

    agent = _make_agent(tmp_path)
    st = SimpleNamespace(
        loom_task=None,
        session_id="s_diag",
        model_id="test/model",
        tr=SimpleNamespace(
            working_messages=[
                lt.ChatMessage(role=lt.Role.USER, content="oi"),
                lt.ChatMessage(
                    role=lt.Role.ASSISTANT,
                    tool_calls=[
                        lt.ToolCall(id="c1", name="notify_user", arguments="{}"),
                        lt.ToolCall(id="c2", name="notify_user", arguments="{}"),
                    ],
                ),
                lt.ChatMessage(role=lt.Role.TOOL, content="{}", tool_call_id="c1", name="notify_user"),
            ],
            reset_iteration=lambda: None,
        ),
        loom_iter=None,
    )

    async def _noop(messages, *, model_id=None):  # type: ignore[no-untyped-def]
        if False:
            yield {}

    agent._loom.run_turn_stream = _noop  # type: ignore[attr-defined]
    with caplog.at_level(logging.WARNING):
        agent._restart_loom_stream(st)  # type: ignore[arg-type]
    assert "notify_user:c2" in caplog.text
    assert "notify_user:c1" not in caplog.text
    st.loom_task.cancel()


async def test_iteration_limit_done_is_not_an_empty_response(tmp_path: Path) -> None:
    """Hitting ``max_iterations`` ends the stream with ``limit_reached`` and then a
    textless ``done`` (``stop_reason=None``). That is the limit, not a flaky empty
    reply: no silent retry (it would reopen another full iteration budget) and no
    misleading ``empty_response`` error."""
    agent = _make_agent(tmp_path)
    invocations: list[Any] = []

    async def _fake_loom_stream(messages, *, model_id=None):  # type: ignore[no-untyped-def]
        invocations.append(1)
        yield {"type": "limit_reached", "iterations": 32}
        yield {
            "type": "done",
            "stop_reason": None,
            "model": "test/model",
            "iterations": 32,
            "input_tokens": 1000,
            "output_tokens": 10,
            "tool_calls": 31,
        }

    agent._loom.run_turn_stream = _fake_loom_stream  # type: ignore[attr-defined]

    events = [
        ev
        async for ev in agent.run_turn_stream(
            "oi", history=None, context=None,
            session_id="s_limit", model_id="test/model",
        )
    ]
    kinds = [e.get("type") for e in events]
    assert len(invocations) == 1, "must not restart the stream after the limit"
    assert "limit_reached" in kinds
    assert "retry" not in kinds
    assert not [e for e in events if e.get("type") == "error"]
