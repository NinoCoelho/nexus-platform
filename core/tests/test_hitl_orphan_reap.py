# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Pendências do sino sem dono vivo (após restart) são encerradas no boot."""

from __future__ import annotations

import pytest

from platform_core.server.events import SessionEvent
from platform_core.server.session_store import SessionStore


@pytest.fixture
def store(tmp_path):
    return SessionStore(db_path=tmp_path / "sessions.sqlite")


def _ask(store, rid):
    store.publish("s1", SessionEvent(kind="user_request", data={
        "request_id": rid, "prompt": "Continuar?", "kind": "confirm", "timeout_seconds": 300}))


def test_orphaned_pending_is_cancelled_but_parked_survives(store):
    _ask(store, "orphan")
    _ask(store, "parked")
    store.persist_hitl_pending(
        session_id="s1", request_id="parked", tool_call_id="t", kind="form", prompt="Dados?",
        choices=None, fields=[], form_title=None, form_description=None, default=None,
        timeout_seconds=300,
    )
    assert store.reap_orphaned_hitl_events() == 1
    by_id = {r["request_id"]: r for r in store.list_hitl_events()}
    assert by_id["orphan"]["status"] == "cancelled" and by_id["orphan"]["reason"] == "orphaned"
    assert by_id["parked"]["status"] == "pending"
    assert store.reap_orphaned_hitl_events() == 0  # idempotente
