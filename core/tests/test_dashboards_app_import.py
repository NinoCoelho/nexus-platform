# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Import of an app's folder widget (``<folder>/_data.md``) into a publishable dashboard."""

from __future__ import annotations

import json
import os

import pytest
import yaml

from platform_core import vault_dashboard as vd
from platform_core.dashboards import DashboardError, DashboardService
from platform_core.dashboards.app_import import rewrite_query
from platform_core.widget_query import _derive_table_name


def _data_md(widgets):
    body = yaml.safe_dump({"widgets": widgets}, sort_keys=False)
    return f"---\n{vd.DASHBOARD_PLUGIN_KEY}: basic\n---\n\n## Dashboard\n\n```yaml\n{body}```\n"


W = [
    {"id": "tot", "title": "Total", "viz_type": "kpi", "query": "SELECT SUM(v) AS total FROM pedidos",
     "query_tables": ["pedidos.csv"], "viz_config": {"value": "total"}, "size": "sm"},
    {"id": "por-cli", "title": "Por cliente", "viz_type": "bar",
     "query": "SELECT c, SUM(v) AS s FROM pedidos p JOIN \"clientes\" ON clientes.id = p.id GROUP BY c",
     "query_tables": ["./pedidos.csv", "clientes.csv"], "size": "lg"},
    {"id": "amb", "title": "Ambiguous", "viz_type": "table",
     "query": "WITH pedidos AS (SELECT 1 AS a) SELECT * FROM pedidos", "query_tables": ["pedidos.csv"]},
    {"id": "sem", "title": "Sem tabelas", "viz_type": "table", "query": "SELECT 1"},
    {"id": "fora", "title": "Fora", "viz_type": "table", "query": "SELECT * FROM x",
     "query_tables": ["../segredo.csv"]},
]


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    (vault / "apps" / "vendas").mkdir(parents=True)
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    (vault / "apps" / "vendas" / "pedidos.csv").write_text("id,c,v\n1,a,10\n2,b,5\n", encoding="utf-8")
    (vault / "apps" / "vendas" / "clientes.csv").write_text("id,n\n1,x\n", encoding="utf-8")
    data = vault / "apps" / "vendas" / "_data.md"
    data.write_text(_data_md(W), encoding="utf-8")
    svc = DashboardService(lambda: vault)
    return svc, vault, data


def test_list_app_widgets(ctx):
    svc, *_ = ctx
    ids = [w["id"] for w in svc.list_app_widgets("apps/vendas")]
    assert ids == ["tot", "por-cli", "amb", "sem", "fora"]


def test_copy_maps_fields_and_leaves_app_intact(ctx):
    svc, vault, data = ctx
    before = data.read_bytes()
    d = svc.create("Painel")
    d = svc.import_app_widget(d.id, "apps/vendas", "tot")
    w = d.widgets[0]
    assert w.type == "kpi" and (w.w, w.h) == (3, 2)
    assert w.config["value"] == "total" and w.config["title"] == "Total"
    assert w.source["tables"] == ["apps/vendas/pedidos.csv"]
    assert data.read_bytes() == before
    assert svc.get(d.id).widgets[0].to_dict() == w.to_dict()  # persisted and valid


def test_query_rewritten_and_executes(ctx):
    svc, *_ = ctx
    d = svc.create("Painel")
    d = svc.import_app_widget(d.id, "apps/vendas", "por-cli")
    w = d.widgets[0]
    assert (w.w, w.h) == (12, 4)
    assert w.source["tables"] == ["apps/vendas/pedidos.csv", "apps/vendas/clientes.csv"]
    q = w.source["query"]
    assert "appsvendaspedidos p" in q and "JOIN appsvendasclientes ON" in q and "appsvendasclientes.id" in q
    assert "pedidos" not in q.replace("appsvendaspedidos", "")
    res = svc.resolve_widget(d.id, w.id)
    assert res["row_count"] == 1


def test_ambiguous_query_fails_clearly(ctx):
    svc, *_ = ctx
    d = svc.create("Painel")
    with pytest.raises(DashboardError, match="com segurança"):
        svc.import_app_widget(d.id, "apps/vendas", "amb")
    with pytest.raises(DashboardError, match="query_tables"):
        svc.import_app_widget(d.id, "apps/vendas", "sem")
    assert svc.get(d.id).widgets == []


def test_rewrite_leaves_strings_and_columns_alone():
    q = "SELECT 'from pedidos' AS x, t.pedidos FROM pedidos t"
    assert rewrite_query(q, {"pedidos": "N"}) == "SELECT 'from pedidos' AS x, t.pedidos FROM N t"
    with pytest.raises(DashboardError):
        rewrite_query("SELECT pedidos FROM pedidos", {"pedidos": "N"})


def test_rewrite_allows_output_alias_named_like_table():
    q = "SELECT m, COUNT(*) AS pedidos FROM pedidos GROUP BY m ORDER BY pedidos"
    assert rewrite_query(q, {"pedidos": "N"}) == "SELECT m, COUNT(*) AS pedidos FROM N GROUP BY m ORDER BY pedidos"
    sub = "SELECT * FROM (SELECT COUNT(*) AS pedidos FROM pedidos) x"
    assert rewrite_query(sub, {"pedidos": "N"}) == "SELECT * FROM (SELECT COUNT(*) AS pedidos FROM N) x"
    with pytest.raises(DashboardError):
        rewrite_query("SELECT 1 FROM t AS pedidos", {"pedidos": "N"})


def test_path_escape_rejected(ctx, tmp_path):
    svc, vault, _ = ctx
    d = svc.create("Painel")
    with pytest.raises(DashboardError):
        svc.import_app_widget(d.id, "apps/vendas", "fora")
    for bad in ("../x", "apps/../..", "", "/etc"):
        with pytest.raises((DashboardError, FileNotFoundError)):
            svc.import_app_widget(d.id, bad, "tot")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "_data.md").write_text(_data_md(W), encoding="utf-8")
    os.symlink(outside, vault / "link")
    with pytest.raises(DashboardError, match="fora do vault"):
        svc.import_app_widget(d.id, "link", "tot")
    with pytest.raises(DashboardError, match="fora do vault"):
        svc.list_app_widgets("link")


def test_symlinked_table_rejected(ctx, tmp_path):
    svc, vault, data = ctx
    secret = tmp_path / "s.csv"
    secret.write_text("a\n1\n", encoding="utf-8")
    (vault / "apps" / "vendas" / "pedidos.csv").unlink()
    os.symlink(secret, vault / "apps" / "vendas" / "pedidos.csv")
    d = svc.create("Painel")
    with pytest.raises(DashboardError, match="fora do vault"):
        svc.import_app_widget(d.id, "apps/vendas", "tot")


def test_position_next_free_row(ctx):
    svc, *_ = ctx
    d = svc.create("Painel")
    d = svc.import_app_widget(d.id, "apps/vendas", "tot")
    d = svc.import_app_widget(d.id, "apps/vendas", "por-cli")
    d = svc.import_app_widget(d.id, "apps/vendas", "tot")
    assert [(w.x, w.y) for w in d.widgets] == [(0, 0), (0, 2), (0, 6)]
    assert len({w.id for w in d.widgets}) == 3
    assert svc.import_app_widget(d.id, "apps/vendas", "tot", {"x": 3, "y": 0}).widgets[-1].y == 0


def test_unknown_widget_is_keyerror(ctx):
    svc, *_ = ctx
    d = svc.create("Painel")
    with pytest.raises(KeyError):
        svc.import_app_widget(d.id, "apps/vendas", "nope")


def test_routes_and_tool(ctx):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from platform_core.server.routes.dashboards import router
    from platform_core.tools.dashboard_publish_tool import handle_dashboard_publish_manage_tool

    svc, *_ = ctx
    app = FastAPI()
    app.include_router(router)
    app.state.dashboard_service = svc
    c = TestClient(app)
    did = c.post("/dashboards", json={"title": "P"}).json()["dashboard"]["id"]
    r = c.get("/dashboards/app-widgets", params={"folder": "apps/vendas"})
    assert r.status_code == 200 and len(r.json()["widgets"]) == 5
    r = c.post(f"/dashboards/{did}/import-widget", json={"folder": "apps/vendas", "widget_id": "tot"})
    assert r.status_code == 201 and r.json()["dashboard"]["widgets"][0]["type"] == "kpi"
    assert c.post(f"/dashboards/{did}/import-widget", json={"folder": "apps/vendas", "widget_id": "amb"}).status_code == 422
    assert c.post(f"/dashboards/{did}/import-widget", json={"folder": "apps/vendas", "widget_id": "zz"}).status_code == 404
    assert c.get("/dashboards/app-widgets", params={"folder": "../x"}).status_code == 422
    import asyncio

    out = json.loads(asyncio.run(handle_dashboard_publish_manage_tool(
        {"action": "import_app_widget", "id": did, "folder": "apps/vendas", "widget_id": "por-cli"}, lambda: svc)))
    assert out["ok"] and out["widgets"] == 2


def test_import_title_in_yaml_and_snapshot(ctx):
    from platform_core.dashboards.snapshot import build_snapshot
    svc, *_ = ctx
    d = svc.create("Painel")
    d = svc.import_app_widget(d.id, "apps/vendas", "tot")
    assert "Total" in svc.get_text(d.id)
    assert build_snapshot(svc.get(d.id))["widgets"][0]["title"] == "Total"


# --- real data resolution (the same path build_snapshot uses) ---------------------------------

CSV = "produto,qtd,valor\nA,10,100\nB,5,250\nC,8,90\nA,3,30\n"
SUM_Q = "SELECT produto, SUM(valor) AS total FROM pedidos GROUP BY produto ORDER BY produto"


def _app(tmp_path, monkeypatch, files, tables, folder="Apps/vendas"):
    vault = tmp_path / "v"
    app = vault / folder
    app.mkdir(parents=True)
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    for name, content in files.items():
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        (app / name).write_text(content, encoding="utf-8")
    w = {"id": "valor-por-produto", "title": "Valor", "viz_type": "bar", "query": SUM_Q.replace("pedidos", _derive_table_name(tables[0].removeprefix("./"))),
         "query_tables": tables}
    (app / "_data.md").write_text(_data_md([w]), encoding="utf-8")
    return DashboardService(lambda: vault), folder


def _import_rows(svc, folder):
    from platform_core.dashboards.snapshot import build_snapshot

    d = svc.import_app_widget(svc.create("P").id, folder, "valor-por-produto")
    res = svc.resolve_widget(d.id, d.widgets[0].id)
    snap = build_snapshot(svc.get(d.id))["widgets"][0]
    return d.widgets[0], res, snap


@pytest.mark.parametrize("table", ["pedidos", "pedidos.csv", "./pedidos"])
def test_real_rows_extensionless_and_explicit(tmp_path, monkeypatch, table):
    svc, folder = _app(tmp_path, monkeypatch, {"pedidos.csv": CSV}, [table])
    w, res, snap = _import_rows(svc, folder)
    assert w.source["tables"] == ["Apps/vendas/pedidos.csv"]
    assert "Appsvendaspedidos" in w.source["query"]
    assert {r["produto"]: r["total"] for r in res["rows"]} == {"A": 130, "B": 250, "C": 90}
    assert not snap["error"] and snap["data"]["rows"] == res["rows"]


def test_real_rows_subfolder(tmp_path, monkeypatch):
    svc, folder = _app(tmp_path, monkeypatch, {"dados/pedidos.csv": CSV}, ["dados/pedidos"])
    w, res, _ = _import_rows(svc, folder)
    assert w.source["tables"] == ["Apps/vendas/dados/pedidos.csv"]
    assert {r["produto"]: r["total"] for r in res["rows"]} == {"A": 130, "B": 250, "C": 90}


def test_missing_table_fails_clearly(tmp_path, monkeypatch):
    svc, folder = _app(tmp_path, monkeypatch, {"outro.csv": CSV}, ["pedidos"])
    d = svc.create("P")
    with pytest.raises(DashboardError, match=r"não encontrada.*pedidos\.csv.*pedidos\.tsv"):
        svc.import_app_widget(d.id, folder, "valor-por-produto")
    assert svc.get(d.id).widgets == []


def test_ambiguous_table_fails_clearly(tmp_path, monkeypatch):
    svc, folder = _app(tmp_path, monkeypatch, {"pedidos.csv": CSV, "pedidos.tsv": CSV.replace(",", "\t")}, ["pedidos"])
    with pytest.raises(DashboardError, match=r"ambígua.*pedidos\.csv.*pedidos\.tsv"):
        svc.import_app_widget(svc.create("P").id, folder, "valor-por-produto")
    # explicit extension disambiguates
    svc2, folder2 = _app(tmp_path / "x", monkeypatch, {"pedidos.csv": CSV, "pedidos.tsv": "a\n1\n"}, ["pedidos.csv"])
    assert _import_rows(svc2, folder2)[1]["row_count"] == 3
