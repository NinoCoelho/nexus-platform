"""Retry automático/manual de cards do kanban."""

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
        agent=SimpleNamespace(card_max_retries=retries, card_max_iterations=iterations)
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
    assert calls[1]["max_iterations"] == 50  # budget de card, não o do chat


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
