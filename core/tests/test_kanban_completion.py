# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Human completion of kanban cards: done lanes, complete/reopen, stats, query."""

from __future__ import annotations

import pytest

from platform_core import vault_kanban
from platform_core.vault_kanban import hooks
from platform_core.vault_kanban.boards import _board_stats

from test_kanban_lane_bot import _vault_tmp, bot_home  # noqa: F401


@pytest.fixture()
def board():
    vault_kanban.create_empty("b.md")
    b = vault_kanban.read_board("b.md")
    todo, last = b.lanes[0].id, b.lanes[-1].id
    card = vault_kanban.add_card("b.md", todo, "task")
    return "b.md", todo, last, card


@pytest.fixture()
def events():
    seen: list[tuple[str, dict]] = []

    def _l(event, **info):
        seen.append((event, info))

    hooks.add_card_listener(_l)
    yield seen
    hooks.remove_card_listener(_l)


def test_round_trip_completion_and_lane_done():
    c = vault_kanban.Card(id="1", title="x", completed_at="2026-01-01T00:00:00Z", completed_by="a@b.co")
    b = vault_kanban.Board(title="T", lanes=[
        vault_kanban.Lane(id="a", title="A"),
        vault_kanban.Lane(id="d", title="D", cards=[c], done=True),
    ])
    got = vault_kanban.parse(vault_kanban.serialize(b))
    assert got.lanes[1].done and not got.lanes[0].done
    gc = got.lanes[1].cards[0]
    assert (gc.completed_at, gc.completed_by) == ("2026-01-01T00:00:00Z", "a@b.co")
    assert gc.completed and gc.to_dict()["completed_by"] == "a@b.co"


def test_move_into_done_lane_completes_and_out_reopens(board, events):
    path, todo, last, card = board
    vault_kanban.update_lane(path, last, {"done": True})
    moved = vault_kanban.move_card(path, card.id, last, by="me@x.co")
    assert moved.completed and moved.completed_by == "me@x.co" and moved.checked
    assert [e for e, _ in events if e == "completed"]
    back = vault_kanban.move_card(path, card.id, todo)
    assert not back.completed and not back.checked
    assert [e for e, _ in events if e == "reopened"]


def test_complete_card_moves_to_done_lane_and_reopen_returns(board):
    path, todo, last, card = board
    vault_kanban.update_lane(path, last, {"done": True})
    done = vault_kanban.complete_card(path, card.id, "me@x.co")
    b = vault_kanban.read_board(path)
    assert any(c.id == card.id for c in next(l for l in b.lanes if l.id == last).cards)
    assert done.completed
    assert vault_kanban.complete_card(path, card.id, "other@x.co").completed_by == "me@x.co"
    reopened = vault_kanban.reopen_card(path, card.id)
    assert not reopened.completed
    b = vault_kanban.read_board(path)
    assert any(c.id == card.id for c in b.lanes[0].cards)


def test_complete_without_done_lane_only_marks(board, events):
    path, todo, last, card = board
    got = vault_kanban.complete_card(path, card.id, "me@x.co")
    assert got.completed
    b = vault_kanban.read_board(path)
    assert any(c.id == card.id for c in next(l for l in b.lanes if l.id == todo).cards)
    assert vault_kanban.reopen_card(path, card.id).completed_at is None
    assert [e for e, _ in events if e in ("completed", "reopened")] == ["completed", "reopened"]


def test_stats_flagged_lane_completed_and_legacy_fallback(board):
    path, todo, last, card = board
    b = vault_kanban.read_board(path)
    # legacy: no flag -> last lane heuristic
    vault_kanban.move_card(path, card.id, last)
    assert _board_stats(vault_kanban.read_board(path))["done"] == 1
    # flag a *different* lane: heuristic switches off
    vault_kanban.update_lane(path, b.lanes[0].id, {"done": True})
    stats = _board_stats(vault_kanban.read_board(path))
    assert stats["done"] == 0
    assert stats["lanes"][0]["done"] is True and stats["lanes"][0]["id"] == b.lanes[0].id


def test_overdue_excludes_completed_and_query_filter(board):
    path, todo, last, card = board
    vault_kanban.update_card(path, card.id, {"due": "2000-01-01"})
    assert _board_stats(vault_kanban.read_board(path))["overdue"] == 1
    vault_kanban.complete_card(path, card.id, "me@x.co")
    assert _board_stats(vault_kanban.read_board(path))["overdue"] == 0
    assert vault_kanban.query_boards(completed=True)[0]["completed_by"] == "me@x.co"
    assert vault_kanban.query_boards(completed=False) == []


@pytest.mark.parametrize("flagged", [True, False])
def test_query_counts_done_like_the_board_stats(board, flagged):
    """A card that only sits in the done column (no completed_at) is not open work."""
    path, todo, last, card = board
    vault_kanban.move_card(path, card.id, last)  # before the flag: nothing marks it completed
    if flagged:
        vault_kanban.update_lane(path, last, {"done": True})
    vault_kanban.add_card(path, todo, "open")
    assert [h["title"] for h in vault_kanban.query_boards(completed=False)] == ["open"]
    assert [h["title"] for h in vault_kanban.query_boards(completed=True)] == ["task"]
    assert _board_stats(vault_kanban.read_board(path))["done"] == 1


# --- HTTP routes ------------------------------------------------------------------

from test_kanban_lane_bot import client  # noqa: E402,F401
from platform_core import vault_calendar  # noqa: E402


def test_kanban_routes_complete_reopen_and_patch(client, board, monkeypatch):
    path, todo, last, card = board
    monkeypatch.setenv("NEXUS_USER_EMAIL", "ana@x.co")
    # flag the last lane done through the lane route
    assert client.patch(f"/vault/kanban/lanes/{last}", params={"path": path}, json={"done": True}).status_code == 200
    r = client.post(f"/vault/kanban/cards/{card.id}/complete", params={"path": path})
    assert r.status_code == 200 and r.json()["completed_by"] == "ana@x.co"
    assert client.post("/vault/kanban/query", json={"completed": True}).json()["count"] == 1
    r = client.post(f"/vault/kanban/cards/{card.id}/reopen", params={"path": path})
    assert r.status_code == 200 and "completed_at" not in r.json()
    r = client.patch(f"/vault/kanban/cards/{card.id}", params={"path": path}, json={"completed": True})
    assert r.json()["completed_by"] == "ana@x.co"
    # a drag-drop style move out of the done lane reopens
    r = client.patch(f"/vault/kanban/cards/{card.id}", params={"path": path}, json={"lane": todo})
    assert "completed_at" not in r.json()
    assert client.post("/vault/kanban/cards/nope/complete", params={"path": path}).status_code == 404


@pytest.fixture()
def cal_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from platform_core.server.routes.vault_calendar import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_calendar_routes_complete_reopen(cal_client, monkeypatch):
    client = cal_client
    monkeypatch.setenv("NEXUS_USER_EMAIL", "ana@x.co")
    vault_calendar.create_empty("c.md")
    one = vault_calendar.add_event("c.md", title="once", start="2030-01-01T10:00:00Z")
    rec = vault_calendar.add_event("c.md", title="daily", start="2030-01-01T09:00:00Z", rrule="FREQ=DAILY")
    r = client.post(f"/vault/calendar/events/{one.id}/complete", params={"path": "c.md"})
    assert r.status_code == 200 and r.json()["status"] == "done" and r.json()["completed_by"] == "ana@x.co"
    assert client.post(f"/vault/calendar/events/{rec.id}/complete", params={"path": "c.md"}).status_code == 422
    occ = "2030-01-02T09:00:00Z"
    r = client.post(f"/vault/calendar/events/{rec.id}/complete", params={"path": "c.md"}, json={"occurrence": occ})
    assert r.json()["completed_occurrences"] == [occ]
    q = client.post("/vault/calendar/query", json={"completed": False}).json()
    assert [e["title"] for e in q["events"]] == ["daily"]
    r = client.post(f"/vault/calendar/events/{one.id}/reopen", params={"path": "c.md"})
    assert r.json()["status"] == "scheduled"
