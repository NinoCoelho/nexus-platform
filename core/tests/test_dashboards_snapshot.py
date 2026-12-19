# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""build_snapshot: exact contract, broken widgets, updated_at semantics."""

from __future__ import annotations

import time

import pytest

from platform_core.dashboards import DashboardService, build_snapshot


@pytest.fixture
def svc(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    (v / "nota.md").write_text("# oi", encoding="utf-8")
    return DashboardService(lambda: v)


def test_contract_shape_and_broken_widget_does_not_break(svc):
    d = svc.create("Vendas")
    svc.add_widget(d.id, {"id": "n", "type": "note", "source": "nota.md", "x": 1, "y": 2, "w": 3, "h": 4, "config": {"title": "Nota"}})
    svc.add_widget(d.id, {"id": "quebrado", "type": "image", "source": "sumiu.png"})
    svc.add_widget(d.id, {"id": "t", "type": "text", "config": {"text": "ok"}})
    d = svc.set_access(d.id, {"mode": "restricted", "groups": ["g1"], "users": ["u1"]})
    snap = build_snapshot(d)
    assert list(snap) == ["version", "slug", "title", "updated_at", "branding", "access", "refresh", "widgets"]
    assert snap["version"] == 1 and snap["slug"] == d.slug and snap["title"] == "Vendas"
    assert snap["branding"] is None
    assert snap["access"] == {"mode": "restricted", "groups": ["g1"], "users": ["u1"]}
    n, bad, t = snap["widgets"]
    assert list(n) == ["id", "type", "title", "x", "y", "w", "h", "data", "error"]
    assert (n["title"], n["x"], n["y"], n["w"], n["h"], n["error"]) == ("Nota", 1, 2, 3, 4, None)
    assert n["data"]["markdown"] == "# oi" and "ok" not in n["data"]
    assert bad["data"] is None and "não encontrado" in bad["error"] and bad["title"] == "quebrado"
    assert t["data"]["text"] == "ok" and t["error"] is None


def test_updated_at_moves_only_when_widget_data_changes(svc):
    d = svc.create("V")
    svc.add_widget(d.id, {"id": "n", "type": "note", "source": "nota.md"})
    d = svc.get(d.id)
    first = build_snapshot(d)["updated_at"]
    assert first == d.updated_at
    time.sleep(0.01)
    assert build_snapshot(d)["updated_at"] == first  # same data: clock stays
    (svc._vault_root() / "nota.md").write_text("# mudou", encoding="utf-8")
    later = build_snapshot(d)["updated_at"]
    assert later > first
    # a newer dashboard.updated_at wins over an older data stamp
    time.sleep(0.01)
    d = svc.add_widget(d.id, {"id": "t", "type": "text", "config": {"text": "x"}})
    assert build_snapshot(d)["updated_at"] == d.updated_at and d.updated_at > later
