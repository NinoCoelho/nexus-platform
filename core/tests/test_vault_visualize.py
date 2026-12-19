# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

from platform_core.server.routes.vault_visualize import parse_llm_json, validate_proposals

H = ["Mês", "Receita", "Custo", "Região"]


def test_valid_proposal_is_normalized_to_real_column_names():
    out = validate_proposals([{"type": "Bar", "x": "mês", "y": ["receita", "CUSTO"], "title": "T"}], H)
    assert out == [{"type": "bar", "x": "Mês", "y": ["Receita", "Custo"], "title": "T", "why": ""}]


def test_unknown_columns_and_types_are_dropped():
    raw = [
        {"type": "bar", "x": "Nope", "y": ["Receita"]},
        {"type": "radar", "x": "Mês", "y": ["Receita"]},
        {"type": "line", "x": "Mês", "y": ["Receita", "Ghost"]},
        {"type": "line", "x": "Mês", "y": []},
        "junk",
    ]
    assert validate_proposals(raw, H) == []


def test_aggregations_and_pie_single_series_and_dedupe():
    raw = [
        {"type": "pie", "x": "Região", "y": ["count"]},
        {"type": "pie", "x": "Região", "y": ["count"]},
        {"type": "bar", "x": "Região", "y": "sum:receita"},
        {"type": "bar", "x": "Região", "y": ["sum:ghost"]},
        {"type": "pie", "x": "Mês", "y": ["Receita", "Custo"]},
    ]
    out = validate_proposals(raw, H)
    assert [(o["type"], o["y"]) for o in out] == [("pie", ["count"]), ("bar", ["sum:Receita"]), ("pie", ["Receita"])]


def test_cap_at_five():
    raw = [{"type": "bar", "x": "Mês", "y": [c]} for c in ["Receita", "Custo"]] + [
        {"type": t, "x": "Mês", "y": ["Receita"]} for t in ["line", "area", "stacked-bar", "scatter", "pie"]
    ]
    assert len(validate_proposals(raw, H)) == 5


def test_parse_llm_json_handles_fences_and_prose():
    assert parse_llm_json('```json\n[{"a":1}]\n```') == [{"a": 1}]
    assert parse_llm_json('Aqui: [{"a":1}] ok') == [{"a": 1}]
    assert parse_llm_json("nada") == []


def test_proposal_to_widget_translates_to_sql():
    from platform_core.server.routes.vault_visualize import proposal_to_widget

    w = proposal_to_widget(
        {"type": "stacked-bar", "x": "Mês", "y": ["Receita", "Custo"], "title": "Receita x Custo"},
        sql_table="vendas", query_table="vendas.csv",
    )
    assert w["viz_type"] == "bar" and w["viz_config"]["stacked"] is True
    assert w["viz_config"]["y_fields"] == ["Receita", "Custo"]
    assert w["query"].startswith('SELECT "Mês", "Receita", "Custo" FROM "vendas"')
    assert w["query_tables"] == ["vendas.csv"]
    agg = proposal_to_widget(
        {"type": "pie", "x": "Região", "y": ["sum:Valor"], "title": ""},
        sql_table="vendas", query_table="vendas.csv",
    )
    assert 'SUM("Valor") AS "sum_Valor"' in agg["query"] and "GROUP BY 1" in agg["query"]
    assert agg["viz_config"]["y_field"] == "sum_Valor"
    assert proposal_to_widget(
        {"type": "scatter", "x": "a", "y": ["b"], "title": ""}, sql_table="t", query_table="t.csv",
    ) is None


def test_csv_is_queryable_by_widget_and_source_loads(tmp_path, monkeypatch):
    import platform_core.vault as vault
    from platform_core.server.routes.vault_visualize import load_source
    from platform_core.widget_query import execute_widget_query

    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    (tmp_path / "apps").mkdir()
    (tmp_path / "apps" / "vendas.csv").write_text(
        "regiao,valor\nN,10\nN,5\nS,7\n", encoding="utf-8",
    )
    src = load_source("apps/vendas.csv")
    assert src["headers"] == ["regiao", "valor"] and src["total"] == 3
    assert src["sql_table"] == "vendas" and src["query_table"] == "vendas.csv"
    assert src["folder"] == "apps"
    out = execute_widget_query(
        "apps",
        'SELECT "regiao", SUM("valor") AS "sum_valor" FROM "vendas" GROUP BY 1 ORDER BY 1',
        query_tables=["vendas.csv"],
    )
    assert "error" not in out, out
    assert [(r["regiao"], r["sum_valor"]) for r in out["rows"]] == [("N", 15), ("S", 7)]


def test_visualize_tool_reads_csv(tmp_path, monkeypatch):
    import json as _json
    import platform_core.vault as vault
    from platform_core.tools.visualize_tool import handle_visualize_tool

    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    (tmp_path / "v.csv").write_text("regiao,valor\nN,10\nN,5\nS,7\n", encoding="utf-8")
    out = handle_visualize_tool({"path": "v.csv", "x": "regiao", "y": "sum:valor"})
    assert out.startswith("```nexus-chart"), out
    assert "15" in out and "7" in out
    assert _json.loads(handle_visualize_tool({"path": "missing.csv", "x": "a", "y": "count"}))["ok"] is False


def test_folder_with_only_csv_widgets_is_listed_as_app(tmp_path, monkeypatch):
    import platform_core.vault as vault
    from platform_core import vault_dashboard, vault_datatable_index

    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    (tmp_path / "inbox").mkdir()
    (tmp_path / "inbox" / "v.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    vault_datatable_index.invalidate_cache()
    assert [d["folder"] for d in vault_datatable_index._scan_databases([])] == []
    vault_dashboard.upsert_widget("inbox", {
        "id": "w1", "title": "W", "viz_type": "bar", "query": 'SELECT "a","b" FROM "v"',
        "query_tables": ["v.csv"],
    })
    dbs = vault_datatable_index._scan_databases([])
    assert [(d["folder"], d["table_count"]) for d in dbs] == [("inbox", 0)]


def test_widget_id_ignores_llm_title():
    from platform_core.server.routes.vault_visualize import proposal_to_widget

    base = {"type": "pie", "x": "obs", "y": ["count"]}
    a = proposal_to_widget({**base, "title": "Distribuição"}, sql_table="t", query_table="t.csv")
    b = proposal_to_widget({**base, "title": "Outro título"}, sql_table="t", query_table="t.csv")
    assert a["id"] == b["id"] and a["title"] != b["title"]


def test_upsert_widget_replaces_identical_twin_with_new_id(tmp_path, monkeypatch):
    import platform_core.vault as vault
    from platform_core import vault_dashboard

    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    (tmp_path / "inbox").mkdir()
    base = {"title": "T", "viz_type": "pie", "query": 'SELECT 1', "viz_config": {"x_field": "a"}}
    vault_dashboard.upsert_widget("inbox", {**base, "id": "one"})
    out = vault_dashboard.upsert_widget("inbox", {**base, "id": "two", "title": "Other"})
    assert [w["id"] for w in out["widgets"]] == ["two"]
    other = {**base, "id": "three", "query": "SELECT 2"}
    out = vault_dashboard.upsert_widget("inbox", other)
    assert sorted(w["id"] for w in out["widgets"]) == ["three", "two"]
