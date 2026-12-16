---
name: xlsx-design
description: Create professional, branded Excel workbooks (.xlsx) — data tables with totals, KPI summary sheet, native charts, conditional formatting, print-ready layout — from a JSON spec or a CSV. Use whenever the deliverable is a .xlsx/spreadsheet file ("planilha", "Excel", "exportar para xlsx", dashboards in Excel). Applies the active brand automatically.
type: procedure
role: design
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# xlsx-design

Builds workbooks with openpyxl: brand colors/fonts, **real formulas** (never pasted values), native Excel
charts (editable by the user), frozen header, filters, zebra rows, totals that follow the filter
(`SUBTOTAL`), landscape/fit-to-width printing with page numbers, hidden gridlines.

## Prerequisites (run first)
```bash
soffice --version >/dev/null 2>&1 || { echo "missing: LibreOffice (soffice) -- install with: brew install --cask libreoffice (macOS; if brew says it is installed, brew reinstall --cask libreoffice) | apt-get install libreoffice"; exit 1; }
```
`soffice` is only for the visual/formula check via `doc-verify`. Without it, say the workbook was **not** verified.

## Procedure
1. **Brand**: `brand-kit` skill (`brand.py show`). Client named but no profile → ask before using the default.
2. **Choose the path** (`$SKILL_PYTHON` = `python.path` from `skill_view(name="xlsx-design")`; `K=~/.nexus-platform/skills/xlsx-design/scripts/xlsx_kit.py`):
   - Data already in a CSV → `"$SKILL_PYTHON" $K from-csv data.csv -o out.xlsx --title "Vendas" --chart bar`
     (detects `;`/`,`/tab delimiters, pt-BR decimals, ISO dates, currency columns by header name; adds totals to numeric columns — check the result, rename headers/formats via a spec if needed).
   - Anything richer (summary sheet, several sheets, conditional formats) → write a spec and `"$SKILL_PYTHON" $K build spec.json -o out.xlsx`.
3. **Verify** with `doc-verify` (recalculates in LibreOffice, lists `#REF!`/`#DIV/0!`, renders pages). Fix the spec, rebuild, repeat.
4. Tell the user the path. Mention that formulas calculate when opened in Excel/LibreOffice (previewers such as Quick Look may show blanks).

## Spec reference
```json
{
  "title": "Vendas 2026", "currency": "R$",
  "summary": {                                   // optional: first sheet with KPI cards (+ logo)
    "subtitle": "Consolidado",
    "kpis": [ {"label": "Receita", "agg": "sum|avg|min|max|count", "sheet": "Dados", "column": "valor", "format": "currency"},
              {"label": "Margem", "formula": "=Dados!D9", "format": "pct"} ]   // up to 8 cards
  },
  "sheets": [{
    "name": "Dados", "title": "Receita mensal", "subtitle": "Fonte: ERP",
    "columns": [ {"key": "mes", "header": "Mês", "format": "text"},
                 {"key": "valor", "header": "Receita", "format": "currency", "total": "sum"} ],
    "rows": [ {"mes": "Jan", "valor": 12000} ],          // "=..." strings are kept as formulas; dates as ISO "2026-01-31"
    "conditional": [ {"column": "valor", "rule": "databar|scale|traffic"} ],
    "chart": {"type": "bar|line|pie", "x": "mes", "y": ["valor"], "title": "Receita por mês", "anchor": "H4"}  // default: below the table
  }]
}
```
Formats: `text, int, decimal, currency, pct (value 0.31 = 31%), date, datetime`. `total`: `sum|avg|min|max|count`.
Charts use the brand `chart_palette` in order. Column widths are automatic (override with `"width"`).

## Design rules
- One table per sheet starting at the same place; no merged cells inside data (the summary sheet's KPI cards are the only exception).
- Percentages as fractions with `pct`, money as numbers with `currency` — never strings like "R$ 1.200".
- Computed columns/KPIs are formulas referencing cells, so the user can edit inputs and see results change.
- `traffic` assumes higher = better; for "lower is better" metrics use `scale` or invert the data.
- Sheet names ≤ 31 chars, no `[]:*?/\`.

## Editing an existing workbook
Use openpyxl on the file (via `$SKILL_PYTHON`); keep its styles. Loading with `data_only=True` and saving **drops formulas** — never do that on a file you will save.

## Constraints
- openpyxl cannot calculate formulas; values appear when a spreadsheet app opens the file. `doc-verify` does the recalculation check.
- Images/logo: PNG/JPG only.

## Delivering the file
The `terminal` usually runs in the server sandbox, which cannot see the vault. Build the file under `/workspace`, then deliver it with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<file>"`, `vault_path: "<folder>/<file>"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.
