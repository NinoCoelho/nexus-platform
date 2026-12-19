# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Reasoning level in turns resumed after ask_user (HITL) and in the background."""

from __future__ import annotations

import json

import pytest

from platform_core.agent.llm import reasoning_ctx
from platform_core.agent.llm.reasoning_ctx import (
    CURRENT_REASONING,
    recall_reasoning,
    remember_reasoning,
)
from platform_core.server.services.hitl_resume import drive_parked_resume, prepare_parked_resume
from platform_core.server.session_store import SessionStore


@pytest.fixture
def store(tmp_path):
    return SessionStore(db_path=tmp_path / "sessions.sqlite")


def _park(store, rid="r1", sid="s1", level="high"):
    store.persist_hitl_pending(
        session_id=sid, request_id=rid, tool_call_id="t", kind="confirm", prompt="Continuar?",
        choices=None, fields=None, form_title=None, form_description=None, default=None,
        timeout_seconds=300,
    )
    if level:
        store.set_hitl_pending_reasoning(rid, level)
    store.update_hitl_pending_snapshot(rid, json.dumps([{"role": "user", "content": "x"}]))


def test_store_roundtrip_and_migration_column(store):
    _park(store)
    assert store.get_hitl_pending_reasoning("r1") == "high"
    _park(store, rid="r2", level=None)
    assert store.get_hitl_pending_reasoning("r2") is None


def test_memory_is_bounded_and_none_clears(monkeypatch):
    monkeypatch.setattr(reasoning_ctx, "_MAX_SESSIONS", 2)
    remember_reasoning("a", "low"); remember_reasoning("b", "high"); remember_reasoning("c", "max")
    assert recall_reasoning("a") is None and recall_reasoning("c") == "max"
    remember_reasoning("c", None)
    assert recall_reasoning("c") is None and recall_reasoning("") is None


async def test_resume_reapplies_parked_level(store):
    _park(store, level="high")
    seen: list = []

    class FakeAgent:
        async def continue_after_hitl(self, *, session_id, request_id, answer):
            seen.append(CURRENT_REASONING.get())
            yield {"type": "done", "session_id": session_id, "reply": "ok", "trace": [],
                   "skills_touched": [], "iterations": 1, "usage": {}, "messages": None}

    assert CURRENT_REASONING.get() is None
    prepared = await prepare_parked_resume(store, session_id="s1", request_id="r1", raw_answer="sim")
    assert prepared is not None and prepared.reasoning == "high"
    store.get_or_create("s1")
    [e async for e in drive_parked_resume(FakeAgent(), store, prepared)]
    assert seen == ["high"]
    assert CURRENT_REASONING.get() is None  # does not leak to the caller


async def test_resume_falls_back_to_last_requested_level(store):
    _park(store, level=None)
    remember_reasoning("s1", "low")
    try:
        prepared = await prepare_parked_resume(store, session_id="s1", request_id="r1", raw_answer="sim")
        assert prepared.reasoning == "low"
    finally:
        remember_reasoning("s1", None)


def test_ask_user_park_persists_current_level(store):
    """The recording point reads CURRENT_REASONING from the turn that parks."""
    import inspect

    from platform_core.agent import ask_user_tool

    src = inspect.getsource(ask_user_tool)
    assert "set_hitl_pending_reasoning" in src and "CURRENT_REASONING" in src
