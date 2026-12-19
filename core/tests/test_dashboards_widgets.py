# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dashboard widget handlers: charts/tables, datatable, text, calendar, image, path escape."""

from __future__ import annotations

import pytest

from platform_core import vault_datatable
from platform_core.dashboards import DashboardError, DashboardService
from platform_core.dashboards import widgets as reg


@pytest.fixture
def vault(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    (v / "vendas.csv").write_text("regiao,valor\nsul,10\nnorte,20\nsul,5\n", encoding="utf-8")
    vault_datatable.create_table("pedidos.md", {"fields": [{"name": "item", "kind": "text"}, {"name": "qtd", "kind": "number"}]})
    vault_datatable.add_row("pedidos.md", {"item": "a", "qtd": 3})
    return v


def q(sql, *tables):
    return {"tables": list(tables or ["vendas.csv"]), "query": sql}


SQL = "SELECT regiao, SUM(valor) AS total FROM vendas GROUP BY regiao ORDER BY regiao"


@pytest.mark.parametrize("typ", ["bar", "line", "area", "pie", "donut", "table"])
def test_query_types_return_rows(vault, typ):
    out = reg.resolve(typ, q(SQL), {"x": "regiao", "y": "total"})
    assert out["ok"], out
    assert out["type"] == typ
    assert out["rows"] == [{"regiao": "norte", "total": 20}, {"regiao": "sul", "total": 15}]
    assert [c["name"] for c in out["columns"]] == ["regiao", "total"]
    assert out["config"] == {"x": "regiao", "y": "total"}


def test_kpi_value_default_and_named_column(vault):
    out = reg.resolve("kpi", q("SELECT SUM(valor) AS total, COUNT(*) AS n FROM vendas"), {})
    assert out["ok"] and out["value"] == 35
    out = reg.resolve("kpi", q("SELECT SUM(valor) AS total, COUNT(*) AS n FROM vendas"), {"value": "n"})
    assert out["value"] == 3


def test_query_over_datatable_source(vault):
    out = reg.resolve("table", q("SELECT item, qtd FROM pedidos", "pedidos.md"), {})
    assert out["ok"], out
    assert out["rows"] == [{"item": "a", "qtd": 3.0}]


def test_query_rejects_non_select_and_file_reading_sql(vault):
    for bad in (
        "DELETE FROM vendas",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM '/etc/passwd'",
        "SELECT 1; DROP TABLE vendas",
        "SELECT * FROM glob('/*')",
    ):
        out = reg.resolve("table", q(bad), {})
        assert out["ok"] is False, bad
        assert "source.query" in out["error"], (bad, out)


def test_query_error_surfaces_as_widget_error(vault):
    out = reg.resolve("table", q("SELECT nope FROM vendas"), {})
    assert out["ok"] is False and "consulta falhou" in out["error"]


def test_query_needs_dict_source(vault):
    assert "exige 'source'" in reg.validate_source("kpi", "vendas.csv")
    assert reg.validate_source("kpi", {"tables": [], "query": "SELECT 1"})
    assert reg.validate_source("kpi", {"tables": ["a.csv"], "query": ""})


@pytest.mark.parametrize("bad", ["../x.csv", "a/../../x.csv", "/etc/passwd"])
def test_path_escape_rejected_by_validator(vault, bad):
    svc = DashboardService(lambda: vault)
    d = svc.create("D")
    for widget in (
        {"id": "a", "type": "kpi", "source": q("SELECT 1", bad)},
        {"id": "b", "type": "image", "source": bad},
        {"id": "c", "type": "datatable", "source": bad},
        {"id": "d", "type": "calendar", "source": bad},
    ):
        with pytest.raises(DashboardError):
            svc.add_widget(d.id, widget)


def test_symlink_out_of_vault_fails_at_resolve(vault, tmp_path):
    outside = tmp_path / "secret.csv"
    outside.write_text("a\n1\n", encoding="utf-8")
    (vault / "leak.csv").symlink_to(outside)
    assert reg.validate_source("table", q("SELECT * FROM leak", "leak.csv")) is None  # lexically fine
    out = reg.resolve("table", q("SELECT * FROM leak", "leak.csv"), {})
    assert out["ok"] is False and "escapes" in out["error"]
    png = tmp_path / "x.png"
    png.write_bytes(b"\x89PNG")
    (vault / "x.png").symlink_to(png)
    assert reg.resolve("image", "x.png", {})["ok"] is False
    assert reg.resolve("note", "leak.csv", {})["ok"] is False


def test_datatable_widget(vault):
    out = reg.resolve("datatable", "pedidos.md", {"limit": 10})
    assert out["ok"] and out["rows"][0]["item"] == "a" and out["row_count"] == 1
    assert reg.resolve("datatable", "vendas.csv", {})["ok"] is False


def test_text_widget(vault):
    out = reg.resolve("text", None, {"text": "Olá"})
    assert out["ok"] and out["text"] == "Olá"
    assert reg.resolve("text", None, {})["ok"] is False
    assert reg.validate_source("text", "x.md") is not None


def test_image_widget_data_uri_and_limit(vault):
    (vault / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    out = reg.resolve("image", "logo.png", {"alt": "logo"})
    assert out["ok"] and out["mime"] == "image/png" and out["data_uri"].startswith("data:image/png;base64,")
    (vault / "big.png").write_bytes(b"0" * (reg.IMAGE_MAX_BYTES + 1))
    big = reg.resolve("image", "big.png", {})
    assert big["ok"] is False and "maior" in big["error"]
    (vault / "nota.md").write_text("x", encoding="utf-8")
    assert reg.resolve("image", "nota.md", {})["ok"] is False
    assert reg.resolve("image", "missing.png", {})["ok"] is False


def test_calendar_widget_lists_events(vault):
    from platform_core import vault_calendar

    vault_calendar.create_empty("agenda.md", title="Agenda")
    vault_calendar.add_event("agenda.md", title="Reunião", start="2026-12-20T10:00:00Z")
    out = reg.resolve("calendar", "agenda.md", {})
    assert out["ok"], out
    assert out["count"] == 1 and out["events"][0]["title"] == "Reunião"
    assert reg.resolve("calendar", None, {})["ok"]
    assert reg.resolve("calendar", "naoexiste.md", {})["ok"] is False


# -- markdown: note excerpt + slides ---------------------------------------------

DOC = "intro\n# 1 abc\num\n## 1.1 def\ndois\n### 1.1.1 x\ntres\n# Outro\nquatro\n"


def test_note_section_returns_only_excerpt(vault):
    (vault / "doc.md").write_text(DOC, encoding="utf-8")
    r = reg.resolve("note", "doc.md", {"section": "1 abc", "include_children": False})
    assert r["ok"] and r["markdown"] == "# 1 abc\num" and r["section"] == "1 abc"
    assert "Outro" not in r["markdown"] and "intro" not in r["markdown"]
    r = reg.resolve("note", "doc.md", {"section": "1 abc"})  # children on by default
    assert r["markdown"].endswith("tres") and "quatro" not in r["markdown"]
    r = reg.resolve("note", "doc.md", {})
    assert r["markdown"] == DOC and "section" not in r


def test_note_section_missing_is_clear_error(vault):
    (vault / "doc.md").write_text(DOC, encoding="utf-8")
    r = reg.resolve("note", "doc.md", {"section": "Nada"})
    assert not r["ok"] and "seção não encontrada" in r["error"]


def test_slides_widget_snapshot_shape(vault):
    (vault / "relatorio.md").write_text("# 1 abc\num\n## 1.1 def\n|a|b|\n|-|-|\n|1|2|\n", encoding="utf-8")
    r = reg.resolve("slides", "relatorio.md", {"interval": 20})
    assert r["ok"] and r["type"] == "slides" and r["path"] == "relatorio.md"
    assert r["truncated"] is False and r["interval"] == 20
    assert [(s["title"], s["kind"], s["duration"]) for s in r["slides"]] == [("1 abc", "text", 20), ("1.1 def", "table", 20)]
    assert set(r["slides"][0]) == {"id", "title", "level", "part", "parts", "kind", "markdown", "duration"}
    assert reg.resolve("slides", "relatorio.md", {"interval": "manual"})["slides"][0]["duration"] == 0


def test_slides_untitled_md_uses_file_name_and_rejects_non_md(vault):
    (vault / "sem-titulo.md").write_text("so texto", encoding="utf-8")
    s = reg.resolve("slides", "sem-titulo.md", {})["slides"]
    assert [(x["title"], x["level"]) for x in s] == [("sem-titulo", 0)]
    r = reg.resolve("slides", "vendas.csv", {})
    assert not r["ok"] and "apenas .md" in r["error"]


def test_slides_source_validation(vault):
    assert reg.validate_source("slides", None) and reg.validate_source("slides", {"tables": ["a"]})
    assert reg.validate_source("slides", "../x.md")
    assert reg.validate_source("slides", "doc.md") is None
    assert "slides" in reg.ACCEPTED


@pytest.mark.parametrize("typ,cfg,frag", [
    ("note", {"section": 3}, "config.section"),
    ("note", {"section": "x" * 201}, "config.section"),
    ("note", {"include_children": "sim"}, "config.include_children"),
    ("slides", {"max_level": 0}, "config.max_level"),
    ("slides", {"max_level": 7}, "config.max_level"),
    ("slides", {"max_level": True}, "config.max_level"),
    ("slides", {"grouping": "x"}, "config.grouping"),
    ("slides", {"target_words": 39}, "config.target_words"),
    ("slides", {"target_words": 401}, "config.target_words"),
    ("slides", {"target_words": True}, "config.target_words"),
    ("slides", {"interval": 4}, "config.interval"),
    ("slides", {"interval": 301}, "config.interval"),
    ("slides", {"interval": "rapido"}, "config.interval"),
    ("slides", {"speed": 0.4}, "config.speed"),
    ("slides", {"speed": 2.1}, "config.speed"),
    ("slides", {"include_intro": 1}, "config.include_intro"),
])
def test_md_widget_config_validation_pt_br(vault, typ, cfg, frag):
    s = DashboardService(lambda: vault)
    d = s.create("V")
    with pytest.raises(DashboardError) as ei:
        s.add_widget(d.id, {"type": typ, "source": "doc.md", "config": cfg})
    assert frag in str(ei.value)


def test_md_widget_config_valid_values(vault):
    s = DashboardService(lambda: vault)
    d = s.create("V")
    s.add_widget(d.id, {"id": "a", "type": "slides", "source": "doc.md",
                        "config": {"max_level": 6, "interval": "auto", "speed": 0.5, "include_intro": False}})
    s.add_widget(d.id, {"id": "b", "type": "slides", "source": "doc.md", "config": {"interval": 300, "speed": 2}})
    s.add_widget(d.id, {"id": "c", "type": "note", "source": "doc.md", "config": {"section": "A > B", "include_children": False}})
