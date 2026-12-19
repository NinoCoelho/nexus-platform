# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Responder um HITL em uma superfície avisa todas as outras (``user_request_answered``)."""

from __future__ import annotations

import asyncio

import pytest

from platform_core.server.events import SessionEvent
from platform_core.server.session_store import SessionStore


@pytest.fixture
def store(tmp_path):
    return SessionStore(db_path=tmp_path / "sessions.sqlite")


def _answered(store, sid="s1"):
    return [e.data for _, e in store._replay.get(sid, ()) if e.kind == "user_request_answered"]


def test_live_answer_announces_to_every_surface(store):
    async def go():
        store.register_pending("s1", "r1")
        assert store.resolve_pending("s1", "r1", "sim") is True

    asyncio.run(go())
    assert _answered(store) == [{"request_id": "r1"}]


def test_unknown_request_announces_nothing(store):
    assert store.resolve_pending("s1", "nope", "x") is False
    assert _answered(store) == []


def test_parked_answer_announces_once(store):
    store.persist_hitl_pending(
        session_id="s1", request_id="p1", tool_call_id="t", kind="confirm", prompt="ok?",
        choices=None, fields=[], form_title=None, form_description=None, default=None,
        timeout_seconds=300,
    )
    row = store.mark_hitl_pending_answered("p1", "sim")
    assert row is not None
    assert _answered(store) == [{"request_id": "p1"}]
    # segunda resposta (outra superfície, tarde demais) não anuncia de novo
    store.mark_hitl_pending_answered("p1", "nao")
    assert _answered(store) == [{"request_id": "p1"}]


def test_event_is_global_and_a_prompt_kind():
    from platform_core.server.hitl_routing import PROMPT_KINDS
    from platform_core.server.session_store import pubsub

    assert "user_request_answered" in pubsub._GLOBAL_HITL_KINDS
    assert "user_request_answered" in PROMPT_KINDS
