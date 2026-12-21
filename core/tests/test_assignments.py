# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Assigning cards/events to other users: check before the write, notify after."""

from __future__ import annotations

from pathlib import Path

import pytest

import platform_core.vault as vault
from platform_core import assignments, vault_calendar, vault_kanban


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    monkeypatch.setattr(vault, "_post_write_hooks", lambda *a, **k: None)
    calls: list[dict] = []
    verdict = {"status": "ok"}

    def hook(payload):
        calls.append(payload)
        return {"ok": True, "results": [
            {"email": e, "status": verdict["status"], "message": f"{e} blocked"} for e in payload["assignees"]]}

    assignments.set_hook(hook)
    yield calls, verdict
    assignments.set_hook(None)


def _board() -> tuple[str, str]:
    vault_kanban.create_empty("b.md", "B", ["Todo"])
    board = vault_kanban.read_board("b.md")
    card = vault_kanban.add_card("b.md", board.lanes[0].id, "Report")
    return "b.md", card.id


def test_labels_without_at_are_free_text_and_never_hit_the_gateway(world):
    calls, _ = world
    path, cid = _board()
    vault_kanban.update_card(path, cid, {"assignees": ["joao", "agent"]})
    assert calls == []
    assert vault_kanban.read_board(path).lanes[0].cards[0].assignees == ["joao", "agent"]


def test_email_assignee_checks_then_notifies_once(world):
    calls, _ = world
    path, cid = _board()
    vault_kanban.update_card(path, cid, {"assignees": ["Ana@Corp.com"]})
    assert [c["dry_run"] for c in calls] == [True, False]
    assert calls[1]["assignees"] == ["ana@corp.com"] and calls[1]["kind"] == "kanban_card"
    calls.clear()
    vault_kanban.update_card(path, cid, {"assignees": ["ana@corp.com"], "title": "Report v2"})
    assert calls == []  # already assigned: no repeat alert


def test_refusal_blocks_the_write_and_sends_no_notification(world):
    calls, verdict = world
    path, cid = _board()
    verdict["status"] = "no_access"
    with pytest.raises(assignments.AssignmentError, match="blocked"):
        vault_kanban.update_card(path, cid, {"assignees": ["ana@corp.com"]})
    assert [c["dry_run"] for c in calls] == [True]
    assert vault_kanban.read_board(path).lanes[0].cards[0].assignees == []


def test_gateway_down_refuses_instead_of_assigning_unverified(world):
    def boom(_):
        raise ConnectionError("down")

    assignments.set_hook(boom)
    path, cid = _board()
    with pytest.raises(assignments.AssignmentError, match="try again"):
        vault_kanban.update_card(path, cid, {"assignees": ["ana@corp.com"]})


def test_calendar_event_people_roundtrip_and_notify(world, tmp_path):
    calls, _ = world
    vault_calendar.create_empty("c.md", "C")
    ev = vault_calendar.add_event("c.md", title="Close", start="2026-12-30T10:00:00Z", people=["Ana@corp.com"])
    assert [c["dry_run"] for c in calls] == [True, False] and calls[1]["due"] == "2026-12-30T10:00:00Z"
    again = vault_calendar.find_event(vault_calendar.read_calendar("c.md"), ev.id)[0]
    assert again.people == ["ana@corp.com"] and again.to_dict()["people"] == ["ana@corp.com"]
    calls.clear()
    vault_calendar.update_event("c.md", ev.id, {"people": ["ana@corp.com", "bob@corp.com"]})
    assert calls[-1]["assignees"] == ["bob@corp.com"]


def test_grant_access_is_sent_on_the_notify_phase_too() -> None:
    """The gateway only applies the grant on the non-dry-run call; dropping the flag there
    left the assignee without access and without a notification (found in a live run)."""
    from platform_core import assignments

    seen: list[dict] = []
    assignments.set_hook(lambda p: seen.append(p) or {"ok": True, "results": []})
    try:
        assignments.check("kanban_card", "Shared/T/b.md", "k1", "t", ["a@x.com"], grant=True)
        assignments.notify("kanban_card", "Shared/T/b.md", "k1", "t", ["a@x.com"], grant=True)
    finally:
        assignments.set_hook(None)
    assert [(p["dry_run"], p["grant"]) for p in seen] == [(True, True), (False, True)]
