#!/usr/bin/env python3
"""Branded .xlsx builder from a JSON spec or a CSV (openpyxl). Real formulas, native charts.

  xlsx_kit.py build spec.json -o out.xlsx [--brand NAME]
  xlsx_kit.py from-csv data.csv -o out.xlsx [--title T] [--sheet Dados] [--chart bar] [--brand NAME]

Spec (see SKILL.md for the full reference):
{ "title": "Vendas 2026", "currency": "R$",
  "summary": {"subtitle": "...", "kpis": [{"label": "Receita", "agg": "sum", "sheet": "Dados", "column": "valor", "format": "currency"}]},
  "sheets": [{"name": "Dados", "subtitle": "...",
     "columns": [{"key": "mes", "header": "Mês", "format": "text"}, {"key": "valor", "header": "Receita", "format": "currency", "total": "sum"}],
     "rows": [{"mes": "Jan", "valor": 1200}],
     "conditional": [{"column": "valor", "rule": "databar"}],
     "chart": {"type": "bar", "x": "mes", "y": ["valor"], "title": "Receita por mês"}}] }
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import importlib.util
import json
import re
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.drawing.image import Image as XLImage
from openpyxl.formatting.rule import ColorScaleRule, DataBarRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

AGG = {"sum": "SUM", "avg": "AVERAGE", "min": "MIN", "max": "MAX", "count": "COUNT"}


def _brand_module():
    here = Path(__file__).resolve()
    for cand in (here.parents[2] / "brand-kit" / "scripts" / "brand.py",
                 Path.home() / ".nexus-platform" / "skills" / "brand-kit" / "scripts" / "brand.py"):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("nexus_brand", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    sys.exit("brand-kit skill not found (expected next to xlsx-design or in ~/.nexus-platform/skills)")


def hx(c: str) -> str:
    return c.lstrip("#").upper()


def formats(currency: str) -> dict:
    return {"text": "@", "int": "#,##0", "decimal": "#,##0.00", "currency": f'"{currency}" #,##0.00',
            "pct": "0.0%", "date": "dd/mm/yyyy", "datetime": "dd/mm/yyyy hh:mm"}


NUMERIC = {"int", "decimal", "currency", "pct"}


class Styler:
    def __init__(self, b: dict, currency: str):
        c = b["colors"]
        self.b, self.c, self.fonts, self.sc = b, {k: hx(v) for k, v in c.items()}, b["fonts"], b["type_scale_pt"]
        self.fmt = formats(currency)
        line = Side(style="thin", color="D0D5DD")
        self.row_border = Border(bottom=line)
        self.box = Border(left=line, right=line, top=line, bottom=line)

    def font(self, size=None, bold=False, color="text", italic=False, heading=False) -> Font:
        return Font(name=self.fonts["heading" if heading else "body"], size=size or self.sc["body"],
                    bold=bold, italic=italic, color=self.c.get(color, color))

    def fill(self, color: str) -> PatternFill:
        return PatternFill("solid", start_color=self.c.get(color, color), end_color=self.c.get(color, color))


def logo_path(b: dict) -> str | None:
    p = b.get("logo", {}).get("light_bg")
    return p if p and Path(p).is_file() and Path(p).suffix.lower() in (".png", ".jpg", ".jpeg") else None


def sheet_base(ws, st: Styler, tab_color: str) -> None:
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.tabColor = st.c[tab_color]
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.oddFooter.left.text = "&A"
    ws.oddFooter.right.text = "Página &P de &N"
    ws.print_options.horizontalCentered = True


def heading(ws, st: Styler, title: str, subtitle: str, width_cols: int) -> None:
    ws["A1"] = title
    ws["A1"].font = st.font(st.sc["h1"], True, "primary", heading=True)
    ws.row_dimensions[1].height = st.sc["h1"] * 1.7
    if subtitle:
        ws["A2"] = subtitle
        ws["A2"].font = st.font(st.sc["body"], color="muted", italic=True)
    for col in range(1, max(width_cols, 2) + 1):  # accent underline under the title row
        ws.cell(1, col).border = Border(bottom=Side(style="medium", color=st.c["accent"]))


def infer_width(header: str, values: list, fmt: str) -> float:
    sample = [len(str(header)) + 3] + [len(f"{v:,.2f}") + (4 if fmt == "currency" else 0) if isinstance(v, (int, float))
                                       else 10 if isinstance(v, (dt.date, dt.datetime)) else len(str(v)) for v in values[:200]]
    return max(9, min(48, max(sample) + 2))


def to_value(v, fmt: str):
    if v is None or v == "":
        return None
    if fmt in ("date", "datetime") and isinstance(v, str):
        try:
            d = dt.datetime.fromisoformat(v)
            return d if fmt == "datetime" else d.date()
        except ValueError:
            return v
    return v


def write_data_sheet(wb, st: Styler, spec: dict, idx: int, ranges: dict) -> None:
    ws = wb.create_sheet(spec["name"][:31])
    sheet_base(ws, st, "primary" if idx % 2 == 0 else "secondary")
    cols, rows = spec["columns"], spec.get("rows", [])
    heading(ws, st, spec.get("title", spec["name"]), spec.get("subtitle", ""), len(cols))
    hr = 4                                   # header row
    first, last = hr + 1, hr + len(rows)
    for ci, col in enumerate(cols, 1):
        fmt = col.get("format", "text")
        h = ws.cell(hr, ci, col["header"])
        h.font = st.font(st.sc["body"], True, "FFFFFF")
        h.fill = st.fill("primary")
        h.alignment = Alignment(horizontal="right" if fmt in NUMERIC else "left", vertical="center", wrap_text=True)
        vals = [r.get(col["key"]) for r in rows]
        for ri, r in enumerate(rows):
            cell = ws.cell(first + ri, ci, to_value(r.get(col["key"]), fmt))
            cell.number_format = st.fmt.get(fmt, "@") if fmt != "text" else "General"
            cell.font = st.font()
            cell.alignment = Alignment(horizontal="right" if fmt in NUMERIC else "left", vertical="center")
            cell.border = st.row_border
            if ri % 2 == 1:
                cell.fill = st.fill("surface")
        ws.column_dimensions[get_column_letter(ci)].width = col.get("width") or infer_width(col["header"], vals, fmt)
        ranges[(spec["name"], col["key"])] = (get_column_letter(ci), first, last)
    ws.row_dimensions[hr].height = 26
    ws.freeze_panes = ws.cell(first, 1)
    ws.auto_filter.ref = f"A{hr}:{get_column_letter(len(cols))}{max(last, hr)}"
    ws.print_title_rows = f"{hr}:{hr}"
    if len(cols) > 6:
        ws.page_setup.orientation = "landscape"
    # totals row: SUBTOTAL so it follows the active filter
    if any(c.get("total") for c in cols) and rows:
        tr = last + 1
        ws.cell(tr, 1, "Total").font = st.font(bold=True, color="primary")
        for ci, col in enumerate(cols, 1):
            cell = ws.cell(tr, ci)
            cell.fill = st.fill("surface")
            cell.border = Border(top=Side(style="medium", color=st.c["primary"]))
            if col.get("total") in AGG:
                code = {"sum": 109, "avg": 101, "min": 105, "max": 104, "count": 102}[col["total"]]
                L = get_column_letter(ci)
                cell.value = f"=SUBTOTAL({code},{L}{first}:{L}{last})"
                cell.number_format = st.fmt.get(col.get("format", "decimal"), "General")
                cell.font = st.font(bold=True, color="primary")
                cell.alignment = Alignment(horizontal="right")
    # conditional formatting
    for rule in spec.get("conditional", []):
        key = (spec["name"], rule["column"])
        if key not in ranges or not rows:
            continue
        L, f, l = ranges[key]
        rng = f"{L}{f}:{L}{l}"
        kind = rule.get("rule", "databar")
        if kind == "databar":
            ws.conditional_formatting.add(rng, DataBarRule(start_type="min", end_type="max", color=st.c["secondary"], showValue=True))
        elif kind == "scale":
            ws.conditional_formatting.add(rng, ColorScaleRule(start_type="min", start_color=st.c["surface"], end_type="max", end_color=st.c["secondary"]))
        elif kind == "traffic":  # low = bad, high = good
            ws.conditional_formatting.add(rng, ColorScaleRule(start_type="percentile", start_value=10, start_color=st.c["danger"],
                                                              mid_type="percentile", mid_value=50, mid_color="F2B134",
                                                              end_type="percentile", end_value=90, end_color=st.c["success"]))
    if spec.get("chart") and rows:
        add_chart(ws, st, spec, hr, first, last, len(cols))


def add_chart(ws, st: Styler, spec: dict, hr: int, first: int, last: int, ncols: int) -> None:
    ch = spec["chart"]
    keys = [c["key"] for c in spec["columns"]]
    xi = keys.index(ch["x"]) + 1
    pal = [hx(c) for c in st.b.get("chart_palette", [])] or [st.c["primary"], st.c["secondary"], st.c["accent"]]
    kind = ch.get("type", "bar")
    chart = {"bar": BarChart, "line": LineChart, "pie": PieChart}[kind]()
    if kind == "bar":
        chart.type = "col"
        chart.gapWidth = 60
    chart.title = ch.get("title")
    chart.height, chart.width = ch.get("height_cm", 8.5), ch.get("width_cm", 17)
    if len(ch["y"]) == 1 and kind != "pie":
        chart.legend = None  # a single series needs no legend
    else:
        chart.legend.position = "b"
    cats = Reference(ws, min_col=xi, min_row=first, max_row=last)
    for n, ykey in enumerate(ch["y"]):
        yi = keys.index(ykey) + 1
        chart.add_data(Reference(ws, min_col=yi, min_row=hr, max_row=last), titles_from_data=True)
    chart.set_categories(cats)
    if kind == "pie":
        from openpyxl.chart.series import DataPoint
        s = chart.series[0]
        for i in range(last - first + 1):
            pt = DataPoint(idx=i)
            pt.graphicalProperties.solidFill = pal[i % len(pal)]
            s.dPt.append(pt)
    else:
        for n, s in enumerate(chart.series):
            color = pal[n % len(pal)]
            s.graphicalProperties.solidFill = color
            s.graphicalProperties.line.solidFill = color
            if kind == "line":
                s.graphicalProperties.line.width = 28000
                s.smooth = False
        chart.y_axis.majorGridlines.spPr = None
        chart.y_axis.delete = False
        chart.x_axis.delete = False
    ws.add_chart(chart, ch.get("anchor") or f"A{last + 4}")  # below the table: keeps the printed page narrow


def write_summary(wb, st: Styler, spec: dict, title: str, ranges: dict) -> None:
    ws = wb.active
    ws.title = spec.get("name", "Resumo")
    sheet_base(ws, st, "accent")
    kpis = spec.get("kpis", [])
    heading(ws, st, spec.get("title", title), spec.get("subtitle", ""), max(8, 2 * len(kpis)))
    lp = logo_path(st.b)
    if lp:
        img = XLImage(lp)
        ratio = 36 / img.height
        img.height, img.width = 36, int(img.width * ratio)
        ws.add_image(img, "A4")
    for i in range(1, 2 * max(len(kpis), 4) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 18
    top = 7 if lp else 4
    for n, k in enumerate(kpis):
        c0 = 1 + n * 2 if n < 4 else 1 + (n - 4) * 2
        r0 = top if n < 4 else top + 4
        key = (k["sheet"], k["column"])
        if "formula" in k:
            formula = k["formula"]
        else:
            if key not in ranges:
                sys.exit(f"KPI '{k['label']}': column {k['column']} not found in sheet {k['sheet']}")
            L, f, l = ranges[key]
            formula = f"={AGG[k.get('agg', 'sum')]}('{k['sheet']}'!{L}{f}:{L}{l})"
        for r in range(r0, r0 + 3):
            for c in (c0, c0 + 1):
                ws.cell(r, c).fill = st.fill("surface")
        ws.merge_cells(start_row=r0, start_column=c0, end_row=r0, end_column=c0 + 1)
        ws.merge_cells(start_row=r0 + 1, start_column=c0, end_row=r0 + 2, end_column=c0 + 1)
        lab = ws.cell(r0, c0, k["label"])
        lab.font, lab.alignment = st.font(st.sc["caption"], True, "muted"), Alignment(horizontal="left", indent=1, vertical="bottom")
        val = ws.cell(r0 + 1, c0, formula)
        val.font = st.font(st.sc["h2"], True, "primary", heading=True)
        val.number_format = st.fmt.get(k.get("format", "decimal"), "General")
        val.alignment = Alignment(horizontal="left", indent=1, vertical="center")
        ws.cell(r0, c0).border = Border(top=Side(style="thick", color=st.c["accent"]))
        ws.cell(r0, c0 + 1).border = Border(top=Side(style="thick", color=st.c["accent"]))
    wb.move_sheet(ws, offset=-(len(wb.sheetnames) - 1))


def build(spec: dict, out: Path, brand_name: str | None = None) -> Path:
    b = _brand_module().resolve(brand_name)[0]
    st = Styler(b, spec.get("currency", "R$"))
    wb = Workbook()
    ranges: dict = {}
    # data sheets first (so KPI ranges are known), then the summary is created on the default sheet and moved to front
    first_default = wb.active
    for i, s in enumerate(spec["sheets"]):
        write_data_sheet(wb, st, s, i, ranges)
    if spec.get("summary"):
        write_summary(wb, st, spec["summary"], spec.get("title", "Resumo"), ranges)
    else:
        wb.remove(first_default)
    wb.properties.title = spec.get("title", "")
    wb.properties.creator = b.get("name", "")
    wb.save(out)
    return out

# ───────────────────────────── CSV ─────────────────────────────

NUM = re.compile(r"^-?\d+([.,]\d+)?$")
CURRENCY_HINT = re.compile(r"valor|preço|preco|receita|total|custo|price|amount|revenue|cost|salary|salário", re.I)


def _num(s: str) -> float | int | None:
    s = s.strip()
    if not NUM.match(s.replace(" ", "")):
        return None
    f = float(s.replace(",", "."))
    return int(f) if f.is_integer() and "." not in s and "," not in s else f


def spec_from_csv(path: Path, title: str, sheet: str, chart: str | None) -> dict:
    text = path.read_text("utf-8-sig")
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    raw = list(csv.reader(text.splitlines(), dialect))
    head, body = raw[0], [r for r in raw[1:] if any(x.strip() for x in r)]
    cols, rows = [], [dict() for _ in body]
    for ci, h in enumerate(head):
        vals = [r[ci].strip() if ci < len(r) else "" for r in body]
        nonempty = [v for v in vals if v]
        key = f"c{ci}"
        if nonempty and all(_num(v) is not None for v in nonempty):
            conv = [_num(v) if v else None for v in vals]
            fmt = "int" if all(isinstance(v, int) for v in conv if v is not None) else "decimal"
            if CURRENCY_HINT.search(h):
                fmt = "currency"
        elif nonempty and all(re.match(r"^\d{4}-\d{2}-\d{2}", v) for v in nonempty):
            conv, fmt = vals, "date"
        else:
            conv, fmt = vals, "text"
        col = {"key": key, "header": h.strip(), "format": fmt}
        if fmt in ("currency", "int", "decimal") and not re.search(r"\bid\b|código|codigo|ano|year", h, re.I):
            col["total"] = "sum"
        cols.append(col)
        for r, v in zip(rows, conv):
            r[key] = v
    s = {"name": sheet, "title": title, "columns": cols, "rows": rows}
    nums = [c for c in cols if c["format"] in ("currency", "decimal", "int") and c.get("total")]
    texts = [c for c in cols if c["format"] == "text"]
    if chart and nums and texts:
        s["chart"] = {"type": chart, "x": texts[0]["key"], "y": [nums[0]["key"]], "title": f"{nums[0]['header']} por {texts[0]['header']}"}
    return {"title": title, "sheets": [s]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("spec")
    b.add_argument("-o", "--out", required=True)
    b.add_argument("--brand")
    c = sub.add_parser("from-csv")
    c.add_argument("csv")
    c.add_argument("-o", "--out", required=True)
    c.add_argument("--title")
    c.add_argument("--sheet", default="Dados")
    c.add_argument("--chart", choices=["bar", "line", "pie"])
    c.add_argument("--brand")
    a = ap.parse_args()
    if a.cmd == "build":
        spec = json.loads(Path(a.spec).read_text("utf-8"))
    else:
        p = Path(a.csv)
        spec = spec_from_csv(p, a.title or p.stem, a.sheet, a.chart)
    print(build(spec, Path(a.out), a.brand))


if __name__ == "__main__":
    main()
