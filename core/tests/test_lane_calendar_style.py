# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Calendar color and kanban lane wip_limit/color persistence."""

from __future__ import annotations

from pathlib import Path

import pytest

import platform_core.vault as vault_module
from platform_core import vault_calendar, vault_kanban


@pytest.fixture(autouse=True)
def _vault_tmp(tmp_path: Path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    monkeypatch.setattr(vault_module, "_VAULT_ROOT", root)
    return root


def test_calendar_color_round_trip_and_clear():
    vault_calendar.create_empty("c.md", title="C")
    assert vault_calendar.read_calendar("c.md").to_dict()["color"] is None
    vault_calendar.update_calendar("c.md", {"color": "danger"})
    assert vault_calendar.read_calendar("c.md").color == "danger"
    assert [s.to_dict()["color"] for s in vault_calendar.list_calendars()] == ["danger"]
    vault_calendar.update_calendar("c.md", {"color": ""})
    assert vault_calendar.read_calendar("c.md").color is None


def test_lane_wip_and_color_round_trip():
    vault_kanban.create_empty("b.md")
    lane_id = vault_kanban.read_board("b.md").lanes[0].id
    vault_kanban.update_lane("b.md", lane_id, {"wip_limit": 3, "color": "warning"})
    lane = vault_kanban.read_board("b.md").lanes[0]
    assert (lane.wip_limit, lane.color) == (3, "warning")
    d = lane.to_dict()
    assert d["wip_limit"] == 3 and d["color"] == "warning"
    vault_kanban.update_lane("b.md", lane_id, {"wip_limit": None, "color": ""})
    lane = vault_kanban.read_board("b.md").lanes[0]
    assert lane.wip_limit is None and lane.color is None
    assert "wip_limit" not in lane.to_dict()


def test_lane_wip_invalid_rejected():
    vault_kanban.create_empty("b.md")
    lane_id = vault_kanban.read_board("b.md").lanes[0].id
    with pytest.raises(ValueError):
        vault_kanban.update_lane("b.md", lane_id, {"wip_limit": "abc"})


def test_old_board_without_fields_parses_unchanged():
    vault_kanban.create_empty("b.md")
    text = vault_module.read_file("b.md")["content"]
    assert "lane_wip" not in text and "lane_colors" not in text
    board = vault_kanban.parse(text)
    assert all(ln.wip_limit is None and ln.color is None for ln in board.lanes)
