# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Overflow in the middle of a tool turn must not end in an error without
a last attempt: with the ladder spent, the turn trims to fit and answers
without tools. Also: degrade measures the budget at the minimum profile, and the
exhausted message does not tell the user to open a new chat."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from platform_core.agent.context import DEGRADED_CONTEXT, TOOL_BUDGET_EXCEEDED
from platform_core.agent.loop import overflow
from platform_core.agent.loop.agent import Agent, _StreamTurnState
from platform_core.agent.loop.overflow_rescue import RUNG_FINISH, RescueLadder, exhausted_detail


class _Exhausted(RescueLadder):
    def next_rung(self, session_id: str) -> str | None:
        return None

    def rungs_used(self, session_id: str) -> list[str]:
        return ["trim", "degrade"]


def _fake_agent(restart_on: set[str]) -> tuple[Any, list[str]]:
    calls: list[str] = []

    async def rescue(st: Any, ev: Any, rung: str):
        calls.append(rung)
        if rung in restart_on:
            st.restart = True
        if False:  # pragma: no cover - makes the function a generator
            yield {}

    fake = SimpleNamespace(
        _log_llm_error=lambda **_: None,
        _nexus_cfg=SimpleNamespace(agent=SimpleNamespace(context_rescue=True)),
        _rescue_ladder=_Exhausted(),
        _rescue_context_overflow=rescue,
    )
    return fake, calls


def _state() -> Any:
    st = SimpleNamespace(session_id="s1", model_id="auto", ctx_window=32000, restart=False)
    st._finish_pass_used = False
    return st


async def _run(fake: Any, st: Any) -> list[dict]:
    ev = {"estimated_input_tokens": 26793, "context_window": 32000}
    return [e async for e in Agent._handle_context_overflow(fake, st, ev)]


async def test_exhausted_ladder_gets_one_finish_pass() -> None:
    TOOL_BUDGET_EXCEEDED.set(False)
    fake, calls = _fake_agent(restart_on={RUNG_FINISH})
    st = _state()
    events = await _run(fake, st)
    assert calls == [RUNG_FINISH]
    assert st.restart and not [e for e in events if e.get("type") == "error"]
    assert TOOL_BUDGET_EXCEEDED.get() is True  # responde sem ferramentas


async def test_second_overflow_in_the_same_turn_reports_exhaustion() -> None:
    fake, calls = _fake_agent(restart_on={RUNG_FINISH})
    st = _state()
    st._finish_pass_used = True
    events = await _run(fake, st)
    assert calls == []
    [err] = [e for e in events if e.get("type") == "error"]
    assert "new_session" not in err["actions"]


def test_finish_state_field_exists() -> None:
    assert "_finish_pass_used" in _StreamTurnState.__dataclass_fields__


def test_degraded_session_budgets_on_the_minimal_tier(monkeypatch) -> None:
    costs = {"full": 13000, "compact": 9000, "minimal": 3000}
    monkeypatch.setattr(overflow, "tools_and_system_overhead", lambda p: costs[p])
    monkeypatch.setattr(overflow, "profile_for_window", lambda w: "full")
    token = DEGRADED_CONTEXT.set(False)
    try:
        normal = overflow.usable_tokens(32000)
        DEGRADED_CONTEXT.set(True)
        degraded = overflow.usable_tokens(32000)
    finally:
        DEGRADED_CONTEXT.reset(token)
    assert degraded - normal == costs["full"] - costs["minimal"]


def test_exhausted_message_does_not_send_users_to_a_new_chat() -> None:
    text = exhausted_detail(26793, 32000, ["trim", "degrade"])
    assert "new chat" not in text.lower()
    assert "Admin" in text
