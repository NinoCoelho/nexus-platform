# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dashboard HTTP routes + can_dashboards group gate."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from platform_core.dashboards import DashboardService
from platform_core.server.routes.dashboards import router


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    (vault / "nota.md").write_text("hello", encoding="utf-8")
    allowed = {"on": True}
    app = FastAPI()
    app.include_router(router)
    app.state.dashboard_service = DashboardService(lambda: vault, allowed=lambda: allowed["on"])
    return TestClient(app), allowed


def test_group_gate_returns_403_on_every_route(ctx):
    c, allowed = ctx
    c.post("/dashboards", json={"title": "X"})
    allowed["on"] = False
    assert c.get("/dashboards").status_code == 403
    assert c.post("/dashboards", json={"title": "Y"}).status_code == 403
    assert c.get("/dashboards/x").status_code == 403
    assert c.put("/dashboards/x", json={"yaml": "id: x\ntitle: X\n"}).status_code == 403
    assert c.delete("/dashboards/x").status_code == 403
    assert c.post("/dashboards/x/widgets", json={}).status_code == 403
    assert c.get("/dashboards/widget-types").status_code == 403
    assert c.get("/dashboards/md-outline", params={"path": "nota.md"}).status_code == 403


def test_missing_service_is_503():
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get("/dashboards").status_code == 503


def test_crud_and_stable_slug(ctx):
    c, _ = ctx
    r = c.post("/dashboards", json={"title": "Vendas"})
    assert r.status_code == 201
    d = r.json()["dashboard"]
    did, slug, t0 = d["id"], d["slug"], d["updated_at"]
    assert did == "vendas" and slug.startswith("vendas-")

    got = c.get(f"/dashboards/{did}").json()
    assert got["dashboard"]["slug"] == slug and "slug:" in got["yaml"]

    # edit via full YAML with a tampered slug: address does not move
    edited = got["yaml"].replace(slug, "tampered-abc123").replace("title: Vendas", "title: Vendas 2")
    r = c.put(f"/dashboards/{did}", json={"yaml": edited})
    assert r.json()["dashboard"]["slug"] == slug and r.json()["dashboard"]["title"] == "Vendas 2"

    w = c.post(f"/dashboards/{did}/widgets", json={"id": "n", "type": "note", "source": "nota.md"})
    assert w.status_code == 201
    t1 = w.json()["dashboard"]["updated_at"]
    assert t1 > t0
    p = c.patch(f"/dashboards/{did}/widgets/n", json={"x": 4, "w": 8})
    assert p.json()["dashboard"]["updated_at"] > t1
    assert c.get(f"/dashboards/{did}/widgets/n/data").json()["markdown"] == "hello"
    assert c.put(f"/dashboards/{did}/access", json={"mode": "public"}).json()["dashboard"]["slug"] == slug
    assert c.get("/dashboards").json()["dashboards"][0]["access"] == "public"

    new = c.post(f"/dashboards/{did}/regenerate-slug").json()["dashboard"]["slug"]
    assert new != slug

    assert c.delete(f"/dashboards/{did}/widgets/n").status_code == 200
    assert c.delete(f"/dashboards/{did}").json() == {"ok": True}
    assert c.get(f"/dashboards/{did}").status_code == 404


def test_set_data_bumps_updated_at(ctx):
    c, _ = ctx
    did = c.post("/dashboards", json={"title": "D"}).json()["dashboard"]["id"]
    t0 = c.post(f"/dashboards/{did}/widgets", json={"id": "n", "type": "note", "source": "nota.md"}).json()["dashboard"]["updated_at"]
    r = c.put(f"/dashboards/{did}/widgets/n/data", json={"data": {"v": 1}})
    assert r.json()["dashboard"]["updated_at"] > t0


def test_invalid_type_is_422(ctx):
    c, _ = ctx
    did = c.post("/dashboards", json={"title": "D"}).json()["dashboard"]["id"]
    r = c.post(f"/dashboards/{did}/widgets", json={"id": "k", "type": "kpi", "source": "nota.md"})
    assert r.status_code == 422 and "source" in r.json()["detail"]["errors"][0]
    r = c.put(f"/dashboards/{did}", json={"yaml": f"id: {did}\ntitle: D\nwidgets:\n  - {{id: z, type: bogus, source: a.md}}\n"})
    assert r.status_code == 422
    assert c.get(f"/dashboards/{did}").json()["dashboard"]["widgets"] == []


def test_widget_not_found_and_types(ctx):
    c, _ = ctx
    did = c.post("/dashboards", json={"title": "D"}).json()["dashboard"]["id"]
    assert c.patch(f"/dashboards/{did}/widgets/nope", json={"x": 1}).status_code == 404
    t = c.get("/dashboards/widget-types").json()
    assert "kpi" in t["accepted"] and "note" in t["accepted"] and "slides" in t["accepted"] and t["planned"] == []


def test_widget_title_via_post_and_patch(ctx):
    c, _ = ctx
    did = c.post("/dashboards", json={"title": "T"}).json()["dashboard"]["id"]
    body = {"id": "nota", "type": "note", "title": "Status", "source": "nota.md", "x": 0, "y": 0, "w": 4, "h": 3}
    assert c.post(f"/dashboards/{did}/widgets", json=body).status_code == 201
    snap = lambda: c.get(f"/dashboards/{did}/snapshot").json()["snapshot"]["widgets"][0]["title"]  # noqa: E731
    assert snap() == "Status"
    assert "Status" in str(c.get(f"/dashboards/{did}").json())
    assert c.patch(f"/dashboards/{did}/widgets/nota", json={"title": "Outro"}).status_code == 200
    assert snap() == "Outro"
    assert "Outro" in str(c.get(f"/dashboards/{did}").json())


def test_md_outline_route(ctx):
    c, allowed = ctx
    vault = __import__("os").environ["NEXUS_VAULT_DIR"]
    from pathlib import Path

    (Path(vault) / "doc.md").write_text("# A\num dois\n## B\n# A\nx\n", encoding="utf-8")
    (Path(vault) / "dados.csv").write_text("a\n1\n", encoding="utf-8")
    r = c.get("/dashboards/md-outline", params={"path": "doc.md"})
    assert r.status_code == 200
    assert r.json() == {"path": "doc.md", "sections": [
        {"level": 1, "title": "A", "ref": "A", "ordinal": 1, "words": 2},
        {"level": 2, "title": "B", "ref": "A > B", "ordinal": 1, "words": 0},
        {"level": 1, "title": "A", "ref": "A#2", "ordinal": 2, "words": 1},
    ]}
    for bad, code in [("../x.md", 422), ("/etc/passwd.md", 422), ("dados.csv", 422), ("nao-existe.md", 404), ("", 422)]:
        resp = c.get("/dashboards/md-outline", params={"path": bad})
        assert resp.status_code == code, bad
        assert isinstance(resp.json()["detail"], str)
    assert "apenas arquivos .md" in c.get("/dashboards/md-outline", params={"path": "dados.csv"}).json()["detail"]
    allowed["on"] = False
    assert c.get("/dashboards/md-outline", params={"path": "doc.md"}).status_code == 403
