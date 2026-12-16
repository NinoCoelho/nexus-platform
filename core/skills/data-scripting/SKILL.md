---
name: data-scripting
description: Use when working with .csv / .tsv / .json / data-tables / datatable apps - "import this", "analyze that", "transform these rows", monthly trends, joins, bulk imports. Picks the right tool (vault_csv, datatable_manage), runs the schema -> plan -> analyze -> evaluate loop and recovers from common failures. Use after `scripting-plan` has gated the request. Skip for prose notes (vault_read/vault_write) or kanban boards (kanban_manage).
type: procedure
role: data
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# data-scripting

The "what tool, in what order, when something fails" playbook. Pair with `scripting-plan` (which forces the planning gate). This skill assumes you're already past the plan and need to actually do the work.

## The 4-step analysis loop (mandatory for all analytical tasks)

Every analytical task follows this exact sequence. Do not skip steps.

### Step 1: UNDERSTAND — metadata only, no rows

Gather schema, types, distributions, row counts. **No raw data enters context.**

| Goal | Tool call |
|---|---|
| CSV shape | `vault_csv action=schema` → columns, types, row_count |
| CSV column stats | `vault_csv action=describe` → count, nulls, distinct, min/max/mean, top values |
| Data-table structure | `datatable_manage action=view` → schema, types, relations, row_count + 3 sample rows |
| Cross-file joins | `vault_csv action=relationships` → scored column pairs |

**Never** call `list_rows`, `find_rows`, or `query` without `summarize` in step 1. These return raw rows. You don't need raw rows to understand a data model.

### Step 2: PLAN — what to extract and how to validate

Write a 3-line plan stating:
1. What data to extract (which columns, filters, joins)
2. What transformations/aggregations to apply
3. How to validate the results (row counts, sanity checks, cross-totals)

The plan lives in your reasoning text. Keep it short.

### Step 3: EXECUTE — generate code, run locally

**For complex analysis**: use `analyze`.

- `vault_csv action=analyze path=<csv> script="..."`
- `datatable_manage action=analyze path=<table.md> script="..."`

The variable `t` is a pandas DataFrame with all rows. Pre-loaded: `duckdb`, `pandas` (as `pd`), `numpy` (as `np`). Available validation helpers:
- `assert_row_count(min=None, max=None)` — check row count bounds
- `assert_no_nulls(columns=None)` — check for nulls
- `assert_unique(column)` — check for duplicates
- `assert_range(column, min=None, max=None)` — check numeric bounds

Use `print()` to output your report. Output capped at ~4000 chars. 30-second timeout.

**For simple aggregations**: use `query` with GROUP BY. Results >30 rows are auto-summarized.

- `vault_csv action=query path=<csv> sql="SELECT ... GROUP BY ..."`
- `datatable_manage action=query path=<table.md> sql="SELECT ... GROUP BY ..."`

### Step 4: EVALUATE — read the report, present to user

You receive only the `print()` output or query summary. Evaluate:
- Do the numbers make sense? (cross-check with row counts from step 1)
- Did validation pass? (look for PASS/FAIL lines)
- Is the answer complete, or do you need another analysis pass?

If validation failed → adjust the script and re-run (back to step 3).

## Tool selection (read this first, don't guess)

| Job | Tool | Notes |
|---|---|---|
| Inspect a `.csv`/`.tsv` shape | `vault_csv action=schema` | First move on any CSV. Returns metadata only. |
| Per-column stats | `vault_csv action=describe` | count, nulls, distinct, min/max/mean, top values. |
| Sample N rows of a CSV | `vault_csv action=sample` | Default 20 rows. `mode: head\|tail\|random`. |
| **Complex analysis** | `vault_csv action=analyze` | Python script with pandas DataFrame `t`. Prints report. |
| Simple SQL aggregation | `vault_csv action=query` | GROUP BY queries. Auto-summarizes >30 rows. |
| Discover joins / FKs | `vault_csv action=relationships` | Score by name similarity + value overlap. |
| Data-table structure | `datatable_manage action=view` | Schema + row_count + 3 sample rows. **No full dump.** |
| **Complex table analysis** | `datatable_manage action=analyze` | Python script with pandas DataFrame `t`. Prints report. |
| Simple table SQL | `datatable_manage action=query` | Auto-summarizes >30 rows. |
| Paginated row browsing | `datatable_manage action=list_rows` | Default 25, max 200. For CRUD verification, not analysis. |
| Lookup by value | `datatable_manage action=find_rows` | `where` + `q`. Default 25, max 200. For single-row lookups only. |
| Bulk insert | `datatable_manage action=add_rows` / `import_csv` | One-shot when possible. |
| Inspect a JSON file | `vault_read` (small) or `terminal` + `head -c 4096` | For huge JSON: `jq` / `python3 -c`. |
| Search vault by keyword | `vault_search` (FTS) or `vault_semantic_search` | FTS for exact tokens; semantic for fuzzy. |
| Shell one-liner | `terminal` | HITL-gated; YOLO auto-approves. |

**The most common mistake**: calling `vault_read` on a `.csv`. That dumps raw text into context (expensive) and ignores DuckDB. **Don't.** First read on any CSV is `vault_csv action=schema`.

**The second most common mistake**: using `list_rows` or `find_rows` for analysis. These return raw rows to context. Use `query` with GROUP BY or `analyze` with Python instead. The model should never receive raw datasets — only summaries and reports.

### Dispatch by file extension (don't cross the streams)

| Path | Tool |
|---|---|
| `*.csv` / `*.tsv` | `vault_csv` |
| `*.md` with frontmatter `data-table-plugin: basic` | `datatable_manage` |
| `*.md` with frontmatter `kanban-plugin: basic` | `kanban_manage` |
| `*.md` (no plugin tag) | `vault_read` / `vault_write` |

**When `vault_csv` returns `hint.tool: datatable_manage`**, switch tools and continue — don't stop.

## More detail (read on demand, via `skill_view` with the file path)

- `reference/analyze-scripts.md` - writing effective `analyze` scripts (template, rules)
- `reference/recovery.md` - failure recovery (ModuleNotFoundError, terminal, script/SQL errors, sub-agent limits)
- `reference/recipes.md` - bulk import, lookups, multi-table writes, anti-patterns, worked examples

Hard rules: never pull raw rows into context for analysis; first read of a CSV is `vault_csv action=schema`; two failed strikes on the same call means pivot tools.
