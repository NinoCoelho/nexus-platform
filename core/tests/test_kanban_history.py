# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Automatic card history: events recorded among the card's comments."""

from __future__ import annotations

import asyncio
import json

import pytest

from platform_core import assignments, vault_kanban
from platform_core.server.kanban_queue import KanbanQueue, reconcile_orphaned_cards
from platform_core.tools.kanban_tool import handle_kanban_tool
from platform_core.vault_kanban import bot_runs, history

from test_kanban_lane_bot import _vault_tmp, bot_home, client  # noqa: F401

ANA = "ana@x.co"
B = "b.md"


@pytest.fixture()
def card(monkeypatch):
    monkeypatch.setenv("NEXUS_USER_EMAIL", ANA)
    vault_kanban.create_empty(B)  # todo / doing / done
    return vault_kanban.add_card(B, "todo", "task", actor=ANA)


def _card():
    return next(c for ln in vault_kanban.read_board(B).lanes for c in ln.cards)


def _events(skip_created=True):
    out = [(c.author, c.event) for c in _card().comments if c.event]
    return out[1:] if skip_created else out


def test_created_and_moved(card):
    vault_kanban.move_card(B, card.id, "doing", by=ANA)
    assert _events(False) == [
        (ANA, {"type": "created", "to": "Todo"}),
        (ANA, {"type": "moved", "from": "Todo", "to": "Doing"})]
    assert _card().comments[1].text == "Moveu de Todo para Doing"


def test_reorder_and_unchanged_save_record_nothing(card):
    vault_kanban.move_card(B, card.id, "todo", 0, by=ANA)
    vault_kanban.update_card(B, card.id, {
        "title": "task", "body": "", "due": None, "priority": "", "labels": [], "assignees": [],
        "session_id": "s", "retries": 2}, actor=ANA)
    assert _events() == []


def test_each_field(card):
    vault_kanban.update_card(B, card.id, {
        "title": "t2", "body": "x", "due": "2027-01-02", "priority": "high",
        "labels": ["a"], "assignees": ["Bia"]}, actor=ANA)
    vault_kanban.update_card(B, card.id, {"priority": None, "assignees": ["Zé"]}, actor=ANA)
    got = [e for _, e in _events()]
    assert {"type": "title", "from": "task", "to": "t2"} in got
    assert {"type": "body"} in got
    assert {"type": "due", "to": "2027-01-02"} in got
    assert {"type": "priority", "to": "high"} in got
    assert {"type": "labels", "added": ["a"]} in got
    assert {"type": "assignees", "added": ["Bia"]} in got
    assert got[-2:] == [{"type": "priority", "from": "high"},
                        {"type": "assignees", "added": ["Zé"], "removed": ["Bia"]}]


def test_body_edits_merge_only_when_consecutive_and_same_author(card):
    for i in range(5):
        vault_kanban.update_card(B, card.id, {"body": f"v{i}"}, actor=ANA)
    assert len(_events()) == 1
    vault_kanban.update_card(B, card.id, {"body": "other"}, actor="bia@x.co")
    vault_kanban.add_comment(B, card.id, "oi", "bia@x.co")
    vault_kanban.update_card(B, card.id, {"body": "again"}, actor="bia@x.co")
    assert [a for a, _ in _events()] == [ANA, "bia@x.co", "bia@x.co"]


def test_old_body_edit_does_not_merge(card):
    c = vault_kanban.Card(id="1", title="x")
    history.record(c, "body", ANA)
    c.comments[0].at = "2020-01-01T00:00:00Z"
    history.record(c, "body", ANA)
    assert len(c.comments) == 2


def test_done_lane_move_is_one_entry(card):
    vault_kanban.update_lane(B, "done", {"done": True})
    vault_kanban.complete_card(B, card.id, ANA)
    vault_kanban.reopen_card(B, card.id, ANA)
    assert [e for _, e in _events()] == [
        {"type": "moved", "from": "Todo", "to": "Done", "completed": True},
        {"type": "moved", "from": "Done", "to": "Todo", "reopened": True}]


def test_complete_without_done_lane(card):
    vault_kanban.complete_card(B, card.id, ANA)
    vault_kanban.reopen_card(B, card.id, ANA)
    assert [e["type"] for _, e in _events()] == ["completed", "reopened"]


def test_run_status_events(card):
    vault_kanban.update_card(B, card.id, {"status": "running"})
    vault_kanban.update_card(B, card.id, {"status": "failed", "error": "exception", "retries": 3})
    vault_kanban.update_card(B, card.id, {"status": "running", "retries": 0, "error": None})
    vault_kanban.update_card(B, card.id, {"status": "done"})
    assert _events() == [
        ("agent", {"type": "status", "to": "running"}),
        ("agent", {"type": "status", "to": "failed", "error": "exception", "retries": 3}),
        ("agent", {"type": "status", "to": "running"}),
        ("agent", {"type": "status", "to": "done"})]


def test_bot_run_end_is_not_recorded_twice(card, monkeypatch):
    monkeypatch.setattr(assignments, "bot_exists", lambda h: True)
    vault_kanban.update_card(B, card.id, {"assignees": ["bot:rev"]}, actor=ANA)
    vault_kanban.add_card_listener(bot_runs.on_card_event)
    try:
        vault_kanban.update_card(B, card.id, {"status": "running"})
        vault_kanban.update_card(B, card.id, {"status": "done"})
    finally:
        vault_kanban.remove_card_listener(bot_runs.on_card_event)
    assert [e for _, e in _events()][1:] == [{"type": "status", "to": "running"}]
    assert _card().comments[-1].author == "bot:rev"


def test_cancel_names_who_stopped_running_and_queued(card):
    other = vault_kanban.add_card(B, "todo", "second")

    async def go():
        q = KanbanQueue()

        async def forever():
            await asyncio.sleep(60)

        for c in (card, other):
            vault_kanban.update_card(B, c.id, {"status": "running"})
            q.submit(B, c.id, forever)
        await asyncio.sleep(0)
        assert q.cancel(B, other.id, actor=ANA)
        task = q._boards[B].running_task
        assert q.cancel(B, card.id, actor=ANA)
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(go())
    for c in vault_kanban.read_board(B).lanes[0].cards:
        last = c.comments[-1]
        assert (last.author, last.event) == (
            ANA, {"type": "status", "to": "failed", "error": "cancelled"})


def test_orphaned_run_is_system(card):
    vault_kanban.update_card(B, card.id, {"status": "running"})
    assert reconcile_orphaned_cards() == 1
    assert _events()[-1] == ("system", {"type": "status", "to": "failed", "error": "incomplete"})


def test_round_trip_and_bad_event():
    c = vault_kanban.Card(id="1", title="x")
    history.record(c, "title", ANA, **{"from": "a --> b", "to": "c\nd"})
    text = vault_kanban.serialize(vault_kanban.Board(title="T", lanes=[
        vault_kanban.Lane(id="a", title="A", cards=[c])]))
    assert vault_kanban.parse(text).lanes[0].cards[0].comments == c.comments
    bad = text.replace('"event": {', '"event": 5, "x": {')
    assert vault_kanban.parse(bad).lanes[0].cards[0].comments[0].event is None


def test_event_cannot_be_deleted(card):
    with pytest.raises(PermissionError):
        vault_kanban.delete_comment(B, card.id, _card().comments[0].id, by=ANA, is_manager=True)


def test_events_never_notify_nor_subscribe_their_author(card, monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(assignments, "_hook", lambda p: sent.append(p) or {"results": []})
    vault_kanban.move_card(B, card.id, "doing", by=ANA)
    assert sent == []
    vault_kanban.add_comment(B, card.id, "oi", "bia@x.co")
    assert sent == []  # Ana only moved the card; she is not a commenter


def test_cap_drops_oldest_events_never_comments():
    c = vault_kanban.Card(id="1", title="x", comments=[
        vault_kanban.models.Comment("h", ANA, "t", "human")])
    for i in range(history.MAX_EVENTS + 5):
        history.record(c, "due", ANA, to=str(i))
    assert c.comments[0].text == "human" and len(c.comments) == history.MAX_EVENTS + 1
    assert c.comments[1].event["to"] == "5"


def test_tool_author_and_slim_results(card):
    out = json.loads(handle_kanban_tool(
        {"action": "move_card", "path": B, "card_id": card.id, "lane": "doing"}))
    assert "comments" not in out["card"] and out["card"]["history_count"] == 2
    assert _events()[-1] == ("agent", {"type": "moved", "from": "Todo", "to": "Doing", "by": ANA})
    handle_kanban_tool({"action": "comment_card", "path": B, "card_id": card.id, "text": "oi"})
    view = json.loads(handle_kanban_tool({"action": "view", "path": B}))["board"]["lanes"][1]["cards"][0]
    assert [c["text"] for c in view["comments"]] == ["oi"] and view["history_count"] == 2
    full = json.loads(handle_kanban_tool({"action": "view", "path": B, "full": True}))
    assert len(full["board"]["lanes"][1]["cards"][0]["comments"]) == 3


def test_create_with_fields_is_one_entry(card, monkeypatch):
    monkeypatch.setattr(assignments, "bot_exists", lambda h: h == "rev")
    fired: list[dict] = []
    vault_kanban.set_bot_assign_hook(lambda **kw: fired.append(kw))
    try:
        made = vault_kanban.add_card(B, "doing", "n", actor=ANA, fields={
            "priority": "low", "labels": ["a"], "assignees": ["bot:rev"]})
    finally:
        vault_kanban.set_bot_assign_hook(None)
    assert [c.event["type"] for c in made.comments] == ["created"]
    assert made.priority == "low" and [f["bot"] for f in fired] == ["rev"]
    with pytest.raises(ValueError):
        vault_kanban.add_card(B, "doing", "bad", fields={"assignees": ["bot:nope"]})
    assert len(vault_kanban.read_board(B).lanes[1].cards) == 1  # nothing half-created


def test_routes_record_the_user(card, client):  # noqa: F811
    q = {"path": B}
    r = client.post("/vault/kanban/cards", params=q, json={"lane": "doing", "title": "n", "priority": "low"})
    assert r.status_code == 201 and r.json()["priority"] == "low"
    cid = r.json()["id"]
    r = client.patch(f"/vault/kanban/cards/{cid}", params=q, json={"lane": "todo", "priority": "high"})
    got = r.json()["comments"]
    assert [(c["author"], c["event"]["type"]) for c in got] == [
        (ANA, "created"), (ANA, "moved"), (ANA, "priority")]
    assert client.delete(f"/vault/kanban/cards/{cid}/comments/{got[0]['id']}", params=q).status_code == 403
    assert client.post("/vault/kanban/cards", params=q,
                       json={"lane": "todo", "title": "n", "priority": "zzz"}).status_code == 422
