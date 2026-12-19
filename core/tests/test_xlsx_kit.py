# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""xlsx-design: spec and CSV paths produce a branded workbook with real formulas (skipped without openpyxl)."""
import importlib.util
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")

ROOT = Path(__file__).resolve().parent.parent / "skills"
_spec = importlib.util.spec_from_file_location("xlsx_kit", ROOT / "xlsx-design" / "scripts" / "xlsx_kit.py")
xlsx_kit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(xlsx_kit)

SPEC = {
    "title": "T",
    "summary": {"kpis": [{"label": "Total", "agg": "sum", "sheet": "Dados", "column": "v", "format": "currency"}]},
    "sheets": [{
        "name": "Dados",
        "columns": [{"key": "m", "header": "Mês", "format": "text"},
                    {"key": "v", "header": "Valor", "format": "currency", "total": "sum"}],
        "rows": [{"m": "a", "v": 10}, {"m": "b", "v": 20.5}],
        "conditional": [{"column": "v", "rule": "databar"}],
        "chart": {"type": "bar", "x": "m", "y": ["v"]},
    }],
}


@pytest.fixture(autouse=True)
def _no_profiles(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_BRAND_HOME", str(tmp_path))
    monkeypatch.delenv("NEXUS_BRAND", raising=False)


def test_build_has_formulas_brand_and_chart(tmp_path):
    out = xlsx_kit.build(SPEC, tmp_path / "o.xlsx")
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["Resumo", "Dados"]
    d = wb["Dados"]
    assert wb["Resumo"]["A5"].value == "=SUM('Dados'!B5:B6)"
    assert d["B7"].value == "=SUBTOTAL(109,B5:B6)"
    assert d["A4"].fill.start_color.rgb.endswith("1F3A5F")  # default brand primary
    assert d.freeze_panes == "A5" and d.auto_filter.ref == "A4:B6"
    assert len(d._charts) == 1 and len(d.conditional_formatting) == 1


def test_from_csv_handles_semicolon_and_ptbr_decimals(tmp_path):
    p = tmp_path / "v.csv"
    p.write_text('Região;Receita\nSul;"1234,50"\nNorte;980\n', "utf-8")
    spec = xlsx_kit.spec_from_csv(p, "V", "Dados", "bar")
    cols = spec["sheets"][0]["columns"]
    assert [c["format"] for c in cols] == ["text", "currency"]
    assert spec["sheets"][0]["rows"][0]["c1"] == 1234.5
    assert spec["sheets"][0]["chart"]["type"] == "bar"
    xlsx_kit.build(spec, tmp_path / "o.xlsx")


def test_missing_kpi_column_fails_loudly(tmp_path):
    bad = {**SPEC, "summary": {"kpis": [{"label": "x", "sheet": "Dados", "column": "nope"}]}}
    with pytest.raises(SystemExit):
        xlsx_kit.build(bad, tmp_path / "o.xlsx")
