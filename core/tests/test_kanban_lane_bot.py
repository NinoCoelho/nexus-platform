# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Kanban lane bot identity: lane.bot round-trip, route patch, dispatch wiring."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

import platform_core.vault as vault_module
from platform_core import vault_kanban
from platform_core.server.project_store import ProjectStore
from platform_core.server.routes.vault_dispatch import _dispatch_impl


@pytest.fixture(autouse=True)
def _vault_tmp(tmp_path: Path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    monkeypatch.setattr(vault_module, "_VAULT_ROOT", root)
    return root


@pytest.fixture()
def bot_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Projects DB in tmp — same DDL as the boot migration (see test_bots_crud)."""
    from platform_core.home import set_user_home
    from platform_core.server.session_store.schema import _PROJECTS_SCHEMA

    set_user_home(tmp_path)
    db_path = tmp_path / "sessions.sqlite"
    conn = sqlite3.connect(db_path)
    conn.executescript(_PROJECTS_SCHEMA)
    # columns the boot migration adds (_ensure_bot_columns) and the store INSERT expects
    for col in ("model", "main_session_id"):
        conn.execute(f"ALTER TABLE projects ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    conn.commit()
    conn.close()
    yield db_path
    set_user_home(None)


class _FakeStore:
    """Minimal SessionStore: records ``create`` kwargs, everything else is a no-op."""

    def __init__(self) -> None:
        self.created: dict | None = None

    def create(self, *, context: str = "", origin: dict | None = None,
               project_id: str | None = None):
        self.created = {"context": context, "origin": origin, "project_id": project_id}
        return SimpleNamespace(id="sess-1")

    def mark_hidden(self, session_id: str) -> None:
        pass

    def rename(self, session_id: str, title: str) -> None:
        pass


def test_lane_bot_round_trip():
    vault_kanban.create_empty("b.md")
    lane_id = vault_kanban.read_board("b.md").lanes[0].id
    vault_kanban.update_lane("b.md", lane_id, {"bot": "  revisor "})
    lane = vault_kanban.read_board("b.md").lanes[0]
    assert lane.bot == "revisor"  # strip, igual ao model
    assert lane.to_dict()["bot"] == "revisor"
    text = vault_module.read_file("b.md")["content"]
    assert "lane_bots" in text
    assert vault_kanban.parse(text).lanes[0].bot == "revisor"  # re-parseado do frontmatter
    vault_kanban.update_lane("b.md", lane_id, {"bot": None})
    lane = vault_kanban.read_board("b.md").lanes[0]
    assert lane.bot is None
    assert "bot" not in lane.to_dict()
    assert "lane_bots" not in vault_module.read_file("b.md")["content"]


def test_old_board_without_bot_parses_unchanged():
    vault_kanban.create_empty("b.md")
    text = vault_module.read_file("b.md")["content"]
    assert "lane_bots" not in text
    board = vault_kanban.parse(text)
    assert all(ln.bot is None for ln in board.lanes)


@pytest.fixture()
def client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from platform_core.server.routes.vault_kanban import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_patch_lane_route_sets_and_clears_bot(client):
    vault_kanban.create_empty("b.md")
    lane_id = vault_kanban.read_board("b.md").lanes[0].id
    r = client.patch(f"/vault/kanban/lanes/{lane_id}", params={"path": "b.md"},
                     json={"bot": "revisor"})
    assert r.status_code == 200 and r.json()["bot"] == "revisor"
    assert vault_kanban.read_board("b.md").lanes[0].bot == "revisor"
    r = client.patch(f"/vault/kanban/lanes/{lane_id}", params={"path": "b.md"},
                     json={"bot": ""})
    assert r.status_code == 200 and "bot" not in r.json()
    assert vault_kanban.read_board("b.md").lanes[0].bot is None


async def test_dispatch_with_bot_creates_session_under_bot(bot_home: Path):
    bot = ProjectStore(bot_home).create(name="Revisor", model="m-bot")
    vault_kanban.create_empty("b.md")
    lane_id = vault_kanban.read_board("b.md").lanes[0].id
    vault_kanban.update_lane("b.md", lane_id, {"bot": bot.handle})
    card = vault_kanban.add_card("b.md", lane_id, "task")

    store = _FakeStore()
    res = await _dispatch_impl(
        path="b.md", card_id=card.id, mode="chat", a=SimpleNamespace(), store=store,
    )
    assert store.created["project_id"] == bot.id  # sessão nasce sob o bot
    assert res["model"] == "m-bot"  # sem lane.model, o modelo do bot dirige o run
    assert vault_kanban.read_board("b.md").lanes[0].cards[0].session_id == "sess-1"


async def test_dispatch_without_bot_keeps_main_agent(bot_home: Path):
    vault_kanban.create_empty("b.md")
    lane_id = vault_kanban.read_board("b.md").lanes[0].id
    card = vault_kanban.add_card("b.md", lane_id, "task")

    store = _FakeStore()
    await _dispatch_impl(
        path="b.md", card_id=card.id, mode="chat", a=SimpleNamespace(), store=store,
    )
    assert store.created["project_id"] is None


async def test_dispatch_unknown_bot_is_a_clear_error(bot_home: Path):
    vault_kanban.create_empty("b.md")
    lane_id = vault_kanban.read_board("b.md").lanes[0].id
    vault_kanban.update_lane("b.md", lane_id, {"bot": "ghost"})
    card = vault_kanban.add_card("b.md", lane_id, "task")

    with pytest.raises(ValueError, match="not found"):
        await _dispatch_impl(
            path="b.md", card_id=card.id, mode="chat", a=SimpleNamespace(),
            store=_FakeStore(),
        )
