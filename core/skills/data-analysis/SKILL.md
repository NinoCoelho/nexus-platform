---
name: data-analysis
description: Analyze a CSV or Excel file - profile the data, find insights, and produce a chart; optionally export results to a formatted workbook. Use when the user says "analisa essa planilha", "perfil dos dados", "insights do CSV", "gráfico de vendas por mês". Skip when the deliverable is only a styled .xlsx from known data (use xlsx-design).
type: procedure
role: data
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# data-analysis

Use when the user wants to understand a dataset (CSV/TSV/xlsx). Skip when they only need a formatted workbook (`xlsx-design`). For tool recovery and bulk imports see `data-scripting`.

## Procedure

1. **Profile first, no raw rows.** For `.csv`/`.tsv` in the vault: `vault_csv action=schema`, then `describe`. Report rows, columns, types, nulls, duplicates, and obvious quality issues.
2. **Excel input.** `vault_csv` does not read `.xlsx`. Stage it with `workspace_transfer` (`direction: "to_workspace"`), then analyze with pandas in `terminal`. If `executed_on` shows the user's computer, use the local path directly.
3. **Insights.** Ask one question per step and answer it with `vault_csv action=query` (SQL aggregations) or `action=analyze` (pandas): top/bottom groups, trends over time, outliers, correlations. Aim for 3-6 insights, each backed by a number.
4. **Chart.** Call `visualize_table` on the CSV (bar, line, pie, ...) and paste the returned `nexus-chart` block in the reply. For aggregated results not in a file, write the fence directly.
5. **Report.** Reply with: Perfil, Insights (bullets with numbers), Gráfico, Limitações (sample size, missing data, assumptions).
6. **Optional export.** If the user wants a file, hand the aggregated results to `xlsx-design` and deliver as below.

## Python environment
Prefer `vault_csv action=analyze` (pandas, numpy, duckdb preloaded). If a script needs extra libraries (e.g. `openpyxl`, `matplotlib`), run it in `terminal` inside a venv:

```bash
python3 -m venv /workspace/.venv && /workspace/.venv/bin/pip install -q pandas openpyxl matplotlib
```

## Delivering the file
Only when a file is produced (workbook, PNG). The `terminal` usually runs in the server sandbox, which cannot see the vault. Build under `/workspace`, then `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<file>"`, `vault_path: "<folder>/<file>"`) and cite the returned `link`. If `executed_on` shows the user's own computer, no transfer is needed.

## Constraints

- Never paste large raw tables into the conversation; aggregate first.
- State assumptions (date format, currency, filters). Do not drop or alter rows silently; report what was excluded.
- Correlation is not causation; flag it when a pattern is suggestive only.
- Do not overwrite the source file; write outputs to a new path.
