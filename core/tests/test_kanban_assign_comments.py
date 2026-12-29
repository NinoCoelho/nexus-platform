# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Card assignees (person | bot:<handle>), bot execution on assignment, comment history."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import platform_core.vault as vault_module
from platform_core import assignments, vault_calendar, vault_kanban
from platform_core.server.project_store import ProjectStore
from platform_core.server.routes.vault_dispatch import _dispatch_impl
from platform_core.vault_kanban import bot_runs
from platform_core.vault_kanban.models import Comment
from platform_core.vault_kanban.parser import encode_comment

from test_kanban_lane_bot import _FakeStore, _vault_tmp, bot_home, client  # noqa: F401


def _written(card):
    """Comments without the automatic history (test_kanban_history.py)."""
    return [c for c in card.comments if not c.event]


@pytest.fixture()
def board():
    vault_kanban.create_empty("b.md")
    lane = vault_kanban.read_board("b.md").lanes[0].id
    return "b.md", lane, vault_kanban.add_card("b.md", lane, "task")


@pytest.fixture()
def bots(monkeypatch):
    monkeypatch.setattr(assignments, "bot_exists", lambda h: h == "revisor")


@pytest.fixture()
def fired():
    calls: list[dict] = []
    vault_kanban.set_bot_assign_hook(lambda **kw: calls.append(kw))
    yield calls
    vault_kanban.set_bot_assign_hook(None)


def test_comment_round_trip_escapes_html_terminator():
    nasty = Comment("c1", "a@b.co", "2026-01-01T00:00:00Z", "fim --> e -- \n nova linha")
    assert "-->" not in encode_comment(nasty)
    card = vault_kanban.Card(id="1", title="x", comments=[nasty, Comment("c2", "agent", "t", "ok")])
    b = vault_kanban.Board(title="T", lanes=[vault_kanban.Lane(id="a", title="A", cards=[card])])
    got = vault_kanban.parse(vault_kanban.serialize(b)).lanes[0].cards[0].comments
    assert [(c.id, c.author, c.text) for c in got] == [
        ("c1", "a@b.co", "fim --> e -- \n nova linha"), ("c2", "agent", "ok")]


def test_malformed_comment_line_is_dropped_not_fatal():
    text = vault_kanban.serialize(vault_kanban.Board(title="T", lanes=[vault_kanban.Lane(
        id="a", title="A", cards=[vault_kanban.Card(id="1", title="x")])]))
    text = text.replace("<!-- nx:id=1 -->", "<!-- nx:id=1 -->\n    <!-- nx:comment={nope -->")
    assert vault_kanban.parse(text).lanes[0].cards[0].comments == []


def test_add_and_delete_comment(board):
    path, _, card = board
    c = vault_kanban.add_comment(path, card.id, "  primeira  ", "ana@x.co")
    assert c.text == "primeira"
    assert vault_kanban.read_board(path).lanes[0].cards[0].comments[-1].author == "ana@x.co"
    with pytest.raises(ValueError):
        vault_kanban.add_comment(path, card.id, "   ", "ana@x.co")
    with pytest.raises(PermissionError):
        vault_kanban.delete_comment(path, card.id, c.id, by="outro@x.co")
    vault_kanban.delete_comment(path, card.id, c.id, by="ANA@x.co")
    assert _written(vault_kanban.read_board(path).lanes[0].cards[0]) == []


def test_assign_bot_fires_hook_once(board, bots, fired):
    path, lane, card = board
    vault_kanban.update_card(path, card.id, {"assignees": ["bot:revisor"]})
    assert fired == [{"path": path, "card_id": card.id, "bot": "revisor"}]
    vault_kanban.update_card(path, card.id, {"assignees": ["bot:revisor"], "title": "t2"})
    assert len(fired) == 1  # saving again does not re-run
    vault_kanban.update_card(path, card.id, {"assignees": ["bot:revisor"]})
    assert len(fired) == 1


def test_move_card_does_not_fire_bot_hook(board, bots, fired):
    path, lane, card = board
    vault_kanban.update_card(path, card.id, {"assignees": ["bot:revisor"]})
    other = vault_kanban.add_lane(path, "Outra").id
    vault_kanban.move_card(path, card.id, other)
    assert len(fired) == 1


def test_unknown_bot_is_refused_before_write(board, bots, fired):
    path, _, card = board
    with pytest.raises(assignments.AssignmentError, match="ghost"):
        vault_kanban.update_card(path, card.id, {"assignees": ["bot:ghost"]})
    assert vault_kanban.read_board(path).lanes[0].cards[0].assignees == []
    assert fired == []


def test_bot_entry_is_not_a_user_ref():
    assert assignments.user_refs(["bot:revisor", "a@b.co"]) == ["a@b.co"]
    assert assignments.bot_refs(["bot:Revisor", "bot:@revisor", "free text"]) == ["revisor"]


def test_patch_route_returns_422_for_unknown_bot(client, board, bots):
    path, _, card = board
    r = client.patch(f"/vault/kanban/cards/{card.id}", params={"path": path},
                     json={"assignees": ["bot:ghost"]})
    assert r.status_code == 422 and "ghost" in r.json()["detail"]


def test_comment_routes(client, board, monkeypatch):
    path, _, card = board
    monkeypatch.setenv("NEXUS_USER_EMAIL", "ana@x.co")
    r = client.post(f"/vault/kanban/cards/{card.id}/comments", params={"path": path}, json={"text": "oi"})
    assert r.status_code == 201 and r.json()["author"] == "ana@x.co"
    cid = r.json()["id"]
    assert client.post(f"/vault/kanban/cards/{card.id}/comments", params={"path": path},
                       json={"text": " "}).status_code == 422
    monkeypatch.setenv("NEXUS_USER_EMAIL", "outro@x.co")
    assert client.delete(f"/vault/kanban/cards/{card.id}/comments/{cid}",
                         params={"path": path}).status_code == 403
    monkeypatch.setenv("NEXUS_USER_EMAIL", "ana@x.co")
    assert client.delete(f"/vault/kanban/cards/{card.id}/comments/{cid}",
                         params={"path": path}).status_code == 204


def test_bot_run_end_leaves_comment(board, bots):
    path, _, card = board
    vault_kanban.update_card(path, card.id, {"assignees": ["bot:revisor"], "session_id": "s-1"})
    bot_runs.on_card_event("done", board=path, card_id=card.id)
    c = _written(vault_kanban.read_board(path).lanes[0].cards[0])
    assert len(c) == 1 and c[0].author == "bot:revisor" and "s-1" in c[0].text
    # a card with no bot assignee gets no automatic comment
    other = vault_kanban.add_card(path, vault_kanban.read_board(path).lanes[0].id, "b")
    bot_runs.on_card_event("failed", board=path, card_id=other.id, error="exception")
    assert _written(vault_kanban.read_board(path).lanes[0].cards[1]) == []


async def test_dispatch_bot_param_wins_over_lane_bot(bot_home):
    lane_bot = ProjectStore(bot_home).create(name="Lane Bot", model="m-lane")
    assigned = ProjectStore(bot_home).create(name="Assigned", model="m-assigned")
    vault_kanban.create_empty("b.md")
    lane = vault_kanban.read_board("b.md").lanes[0].id
    vault_kanban.update_lane("b.md", lane, {"bot": lane_bot.handle})
    card = vault_kanban.add_card("b.md", lane, "t")
    store = _FakeStore()
    await _dispatch_impl(path="b.md", card_id=card.id, mode="chat", a=SimpleNamespace(),
                         store=store, bot=assigned.handle)
    assert store.created["project_id"] == assigned.id


async def test_dispatch_bot_runs_in_lane_without_prompt(bot_home):
    bot = ProjectStore(bot_home).create(name="Solo", model="m")
    vault_kanban.create_empty("b.md")
    lane = vault_kanban.read_board("b.md").lanes[0].id  # no prompt, no bot
    card = vault_kanban.add_card("b.md", lane, "t")
    store = _FakeStore()
    await _dispatch_impl(path="b.md", card_id=card.id, mode="background", a=SimpleNamespace(),
                         store=store, bot=bot.handle)
    assert store.created["project_id"] == bot.id


def test_event_bot_round_trip_and_agent_flag(bots, monkeypatch):
    monkeypatch.setenv("NEXUS_USER_EMAIL", "ana@x.co")
    vault_calendar.create_empty("c.md")
    ev = vault_calendar.add_event("c.md", title="e", start="2026-12-24T10:00:00Z", bot="@Revisor")
    assert ev.bot == "revisor" and ev.is_agent_assigned and ev.bot_owner == "ana@x.co"
    got = vault_calendar.parse(vault_module.read_file("c.md")["content"]).events[0]
    assert got.bot == "revisor" and got.bot_owner == "ana@x.co"
    with pytest.raises(assignments.AssignmentError):
        vault_calendar.update_event("c.md", ev.id, {"bot": "ghost"})
    cleared = vault_calendar.update_event("c.md", ev.id, {"bot": ""})
    assert cleared.bot is None and cleared.bot_owner is None and not cleared.is_agent_assigned
