# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""YOLO separado e orçamento de iterações para execuções sem usuário (agendadas)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from platform_core.agent.ask_user_tool import AskUserHandler
from platform_core.agent.context import CURRENT_SESSION_ID, TURN_MAX_ITERATIONS, UNATTENDED
from platform_core.agent.loop.agent import Agent, _StreamTurnState
from platform_core.server.services.background_turn import TurnResult, run_background_turn
from platform_core.server.settings import SettingsStore


def test_settings_persist_yolo_scheduled(tmp_path):
    store = SettingsStore(path=tmp_path / "settings.json")
    assert store.get().yolo_scheduled is False
    store.update(yolo_scheduled=True)
    assert SettingsStore(path=tmp_path / "settings.json").get().yolo_scheduled is True
    assert store.get().yolo_mode is False  # independente do YOLO do chat


async def test_ask_user_fails_fast_when_unattended_without_yolo():
    handler = AskUserHandler(session_store=object(), yolo_mode_getter=lambda: False)
    sid = CURRENT_SESSION_ID.set("s1")
    tok = UNATTENDED.set(True)
    try:
        for args in (
            {"prompt": "ok?", "kind": "confirm"},
            {"prompt": "qual?", "kind": "choice", "choices": ["a", "b"]},
            {"prompt": "texto", "kind": "text"},
        ):
            res = await handler.invoke(args)
            assert res.ok is False and "no user is available" in (res.error or "")
    finally:
        UNATTENDED.reset(tok)
        CURRENT_SESSION_ID.reset(sid)


def _state(spent=0):
    st = _StreamTurnState.__new__(_StreamTurnState)
    st.iterations_spent = spent
    st.session_id = "s1"
    return st


def _agent(budget):
    a = Agent.__new__(Agent)
    a._nexus_cfg = SimpleNamespace(agent=SimpleNamespace(max_iterations_scheduled=budget))
    return a


def test_auto_extend_only_when_unattended_and_within_budget():
    a, st = _agent(64), _state()
    assert a._auto_extend_unattended(st, 32) is False  # chat interativo: usa o HITL
    tok = UNATTENDED.set(True)
    try:
        assert a._auto_extend_unattended(st, 32) is True   # 32 < 64
        assert st.iterations_spent == 32
        assert a._auto_extend_unattended(st, 32) is False  # 64 >= 64: esgotou
        assert _agent(0)._auto_extend_unattended(_state(), 32) is False  # 0 desliga
        b = TURN_MAX_ITERATIONS.set(100)
        try:
            assert a._auto_extend_unattended(_state(), 32) is True  # override do turno
        finally:
            TURN_MAX_ITERATIONS.reset(b)
    finally:
        UNATTENDED.reset(tok)


class _Session:
    history: list = []
    context = None


class _Store:
    def get_or_create(self, _sid):
        return _Session()

    def replace_history(self, *a, **k): ...
    def bump_usage(self, *a, **k): ...
    def persist_partial_turn(self, *a, **k): ...


class _LimitAgent:
    seen: dict = {}

    async def run_turn_stream(self, *a, **k):
        _LimitAgent.seen = {"unattended": UNATTENDED.get(), "budget": TURN_MAX_ITERATIONS.get()}
        yield {"type": "limit_reached", "iterations": 32}
        yield {"type": "done", "messages": ["m"], "usage": {}, "iterations": 32}


async def test_limit_reached_marks_run_failed_and_sets_context():
    res = await run_background_turn(
        session_id="s1", seed_message="go", agent_=_LimitAgent(), store=_Store(), max_iterations=10,
    )
    assert _LimitAgent.seen == {"unattended": True, "budget": 10}
    assert isinstance(res, TurnResult)
    assert res.limit_reached and res.status == "failed"
    assert "iteration limit" in res.error_note
    assert UNATTENDED.get() is False and TURN_MAX_ITERATIONS.get() is None  # restaurado
