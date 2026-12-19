# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Automatic/manual retry of kanban cards."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import platform_core.vault as vault_module
from platform_core import vault_kanban
from platform_core.server.routes import vault_dispatch_helpers as helpers
from platform_core.server.services.background_turn import TurnResult


@pytest.fixture(autouse=True)
def _vault_tmp(tmp_path: Path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    monkeypatch.setattr(vault_module, "_VAULT_ROOT", root)
    return root


@pytest.fixture
def card():
    vault_kanban.create_empty("b.md", title="B")
    lane = vault_kanban.read_board("b.md").lanes[0]
    return vault_kanban.add_card("b.md", lane.id, "task")


def _agent(retries=2, iterations=50):
    cfg = SimpleNamespace(
        agent=SimpleNamespace(
            card_max_retries=retries, card_max_iterations=iterations, vision_model="", default_model="",
        )
    )
    return SimpleNamespace(_nexus_cfg=cfg)


def _script(monkeypatch, results):
    calls = []

    async def fake(**kw):
        calls.append(kw)
        return results.pop(0)

    async def no_sleep(_):
        return None

    monkeypatch.setattr(helpers, "run_background_turn", fake)
    monkeypatch.setattr(helpers.asyncio, "sleep", no_sleep)
    return calls


def _failed(kind):
    return TurnResult(status="failed", error_kind=kind, error_note=kind)


async def _run(card, agent_):
    await helpers.run_background_agent_turn(
        session_id="s", seed_message="seed", card_path="b.md", card_id=card.id,
        agent_=agent_, store=None,
    )
    return vault_kanban.read_board("b.md").lanes[0].cards[0]


def test_card_meta_round_trip(card):
    vault_kanban.update_card("b.md", card.id, {"status": "failed", "retries": 2, "error": "exception"})
    c = vault_kanban.read_board("b.md").lanes[0].cards[0]
    assert (c.status, c.retries, c.error) == ("failed", 2, "exception")
    vault_kanban.update_card("b.md", card.id, {"error": None, "retries": 0})
    c = vault_kanban.read_board("b.md").lanes[0].cards[0]
    assert c.error is None and c.retries == 0
    with pytest.raises(ValueError):
        vault_kanban.update_card("b.md", card.id, {"error": "bogus"})


async def test_retries_with_continue_then_succeeds(card, monkeypatch):
    calls = _script(monkeypatch, [_failed("iteration_limit"), TurnResult(status="done")])
    c = await _run(card, _agent())
    assert c.status == "done" and c.retries == 1 and c.error is None
    assert len(calls) == 2
    assert calls[0]["seed_message"] == "seed"
    assert "Continue from where you left off" in calls[1]["seed_message"]
    assert calls[1]["max_iterations"] == 50  # card budget, not the chat's


async def test_gives_up_after_max_retries(card, monkeypatch):
    calls = _script(monkeypatch, [_failed("exception")] * 3)
    c = await _run(card, _agent(retries=2))
    assert len(calls) == 3  # 1 run + 2 retries
    assert (c.status, c.retries, c.error) == ("failed", 2, "exception")


async def test_zero_retries_disables_auto_retry(card, monkeypatch):
    calls = _script(monkeypatch, [_failed("incomplete")])
    c = await _run(card, _agent(retries=0))
    assert len(calls) == 1 and c.status == "failed" and c.error == "incomplete"


async def test_board_override_wins_over_global(card, monkeypatch):
    board = vault_kanban.read_board("b.md")
    board.frontmatter["card_max_retries"] = 1
    board.frontmatter["card_max_iterations"] = 7
    vault_kanban.write_board("b.md", board)
    calls = _script(monkeypatch, [_failed("exception")] * 5)
    c = await _run(card, _agent(retries=4, iterations=50))
    assert len(calls) == 2 and c.retries == 1
    assert calls[0]["max_iterations"] == 7


async def test_continue_card_requires_session_and_not_running(card):
    with pytest.raises(ValueError, match="no session"):
        await helpers.continue_card(path="b.md", card_id=card.id, a=_agent(), store=None)
    vault_kanban.update_card("b.md", card.id, {"session_id": "s", "status": "running"})
    with pytest.raises(ValueError, match="already running"):
        await helpers.continue_card(path="b.md", card_id=card.id, a=_agent(), store=None)


def test_reconcile_marks_orphaned_running_cards(card):
    from platform_core.server.kanban_queue import reconcile_orphaned_cards

    vault_kanban.update_card("b.md", card.id, {"status": "running"})
    assert reconcile_orphaned_cards() == 1
    c = vault_kanban.read_board("b.md").lanes[0].cards[0]
    assert (c.status, c.error) == ("failed", "incomplete")
    assert reconcile_orphaned_cards() == 0


# --- endpoint /vault/kanban/cards/{id}/retry e PATCH /vault/kanban -------------


@pytest.fixture
def client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from platform_core.server.routes.vault_kanban import router

    app = FastAPI()
    app.include_router(router)
    app.state.agent = _agent()
    app.state.sessions = object()
    return TestClient(app)


class _FakeQueue:
    def __init__(self):
        self.submitted = []

    def submit(self, path, card_id, run_fn):
        self.submitted.append((path, card_id, run_fn))


def _retry(client, card, mode=None):
    q = {"path": "b.md"}
    if mode:
        q["mode"] = mode
    return client.post(f"/vault/kanban/cards/{card.id}/retry", params=q)


def test_retry_rejects_unknown_mode(client, card):
    r = _retry(client, card, "bogus")
    assert r.status_code == 422


def test_retry_continue_resumes_session_with_fresh_budget(client, card, monkeypatch):
    import asyncio

    from platform_core.server import kanban_queue

    q = _FakeQueue()
    monkeypatch.setattr(kanban_queue, "get_queue", lambda: q)
    runs = []

    async def fake_run(**kw):
        runs.append(kw)

    monkeypatch.setattr(helpers, "run_background_agent_turn", fake_run)
    vault_kanban.update_card(
        "b.md", card.id,
        {"session_id": "sess-1", "status": "failed", "retries": 3, "error": "iteration_limit"},
    )

    r = _retry(client, card, "continue")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "continue" and body["session_id"] == "sess-1"
    assert "Continue from where you left off" in body["seed_message"]

    c = vault_kanban.read_board("b.md").lanes[0].cards[0]
    assert (c.status, c.retries, c.error) == ("running", 0, None)  # fresh budget

    assert len(q.submitted) == 1 and q.submitted[0][:2] == ("b.md", card.id)
    asyncio.run(q.submitted[0][2]())
    assert runs[0]["session_id"] == "sess-1"
    assert runs[0]["seed_message"] == body["seed_message"]
    assert runs[0]["entity_kind"] == "card"


def test_retry_continue_without_session_is_422(client, card):
    vault_kanban.update_card("b.md", card.id, {"status": "failed"})
    r = _retry(client, card, "continue")
    assert r.status_code == 422 and "no session" in r.json()["detail"]


def test_retry_continue_on_running_card_is_422(client, card):
    vault_kanban.update_card("b.md", card.id, {"session_id": "s", "status": "running"})
    r = _retry(client, card, "continue")
    assert r.status_code == 422 and "already running" in r.json()["detail"]


def test_retry_continue_unknown_card_is_404(client, card):
    r = client.post("/vault/kanban/cards/nope/retry", params={"path": "b.md", "mode": "continue"})
    assert r.status_code == 404


@pytest.mark.parametrize("mode", [None, "restart"])
def test_retry_restart_redispatches_card(client, card, monkeypatch, mode):
    from platform_core.server.routes import vault_dispatch

    seen = {}

    async def fake_dispatch(**kw):
        seen.update(kw)
        return {"session_id": "s2", "mode": kw["mode"]}

    monkeypatch.setattr(vault_dispatch, "_dispatch_impl", fake_dispatch)
    r = _retry(client, card, mode)  # restart is the default (compat with the old retry)
    assert r.status_code == 200
    assert seen["path"] == "b.md" and seen["card_id"] == card.id and seen["mode"] == "background"


def test_patch_board_sets_and_clears_card_overrides(client, card):
    r = client.patch("/vault/kanban", params={"path": "b.md"},
                     json={"card_max_retries": 5, "card_max_iterations": 200})
    assert r.status_code == 200
    assert r.json()["card_max_retries"] == 5 and r.json()["card_max_iterations"] == 200
    board = vault_kanban.read_board("b.md")
    assert (board.card_max_retries, board.card_max_iterations) == (5, 200)

    # 0 retries is a valid override (disables); null clears and goes back to the global.
    r = client.patch("/vault/kanban", params={"path": "b.md"},
                     json={"card_max_retries": 0, "card_max_iterations": None})
    assert r.status_code == 200
    board = vault_kanban.read_board("b.md")
    assert board.card_max_retries == 0 and board.card_max_iterations is None


def test_patch_board_rejects_non_integer_override(client, card):
    r = client.patch("/vault/kanban", params={"path": "b.md"}, json={"card_max_retries": "x"})
    assert r.status_code == 422
