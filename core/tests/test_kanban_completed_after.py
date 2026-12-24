"""Cross-board query can ask only for recently finished cards."""

from __future__ import annotations

from platform_core import vault_kanban


def test_completed_after_filters_older_and_open_cards(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("platform_core.vault._vault_root", lambda: tmp_path)
    vault_kanban.create_empty("b.md", title="B", columns=["Todo"])
    lane = vault_kanban.read_board("b.md").lanes[0].id
    done = vault_kanban.add_card("b.md", lane, "done")
    vault_kanban.add_card("b.md", lane, "open")
    vault_kanban.complete_card("b.md", done.id)

    def titles(since: str) -> list[str]:
        return [h["title"] for h in vault_kanban.query_boards(completed_after=since)]

    assert titles("2000-01-01T00:00:00Z") == ["done"]
    assert titles("2999-01-01T00:00:00Z") == []
