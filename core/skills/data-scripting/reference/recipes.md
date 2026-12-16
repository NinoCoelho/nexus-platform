# data-scripting - recipes, anti-patterns, examples

## Bulk-import recipe (CSV → data-table)

1. **Inspect the source.** `vault_csv action=schema path=<csv>`.
2. **Inspect the target.** `datatable_manage action=view path=<table.md>`.
3. **Map columns.** Confirm the mapping in one line of prose.
4. **One-shot.** `datatable_manage action=import_csv path=<table.md> source=<csv> mapping={...}`. Done.
5. **Fallback for transforms.** Use `vault_csv action=analyze` to produce the transformed data, then `add_rows`.

## Lookups — never trust a single page

When the user asks "show me X / find Y / does Z exist," use `datatable_manage action=find_rows`:
- `where: {field: value}` — exact match.
- `q: "<substring>"` — case-insensitive substring across text fields + `_id`.

`list_rows` is for **paginated browsing** (CRUD verification), not lookups. If you scan one page and don't find it, you haven't proven it doesn't exist.

**Concrete failure to avoid**: user asked "show me John Doe" against a 145-row table. Agent called `list_rows` (got 25 rows), didn't see John Doe, answered "not found." John Doe was on page 2.

Rules:
1. Use `find_rows q="John Doe"` for any lookup.
2. If `truncated: true`, you **must** iterate or pivot to `find_rows`.
3. Frame zero-match responses: *"I searched all 145 patients by name — no match for 'John Doe'."*

## Multi-table writes — plan, then verify

1. **Enumerate writes** upfront. List target tables and content.
2. **Execute in dependency order** (parents before children).
3. **Verify.** Call `datatable_manage action=view` on every table you wrote to. Check `row_count` matches expectation.
4. **Surface failures.** If any write failed, say so explicitly.

## Anti-patterns

- **Pulling raw rows into context for analysis.** Use `analyze` (Python) or `query` with GROUP BY. The model should receive reports, not datasets.
- **Using `view` to get all rows.** `view` returns schema + 3 sample rows. For analysis, use `analyze` or `query`.
- **Code theater.** Pasting ` ```python ` blocks instead of calling a tool. If you want to run Python, use `analyze`.
- **`vault_read` on a `.csv`** before `vault_csv schema`. Pulls raw rows into context — expensive and unnecessary.
- **Re-reading the same file across turns.** Cache schema in your reasoning.
- **"I don't have access to your files"** — false when the file is in the vault.
- **"Please share the file"** for a path the user already named.
- **Producing record-shaped output from a `vault_list` alone.** That's hallucination. Read the data first.
- **Retrying the same failing tool call 3+ times.** Two strikes — pivot.
- **Spawning sub-agents that re-discover schema.** Include schema in spawn prompt.

## What good looks like

> User: "What's the monthly revenue trend for 2025? Which products drive the most revenue?"
>
> Turn 1: `vault_csv action=schema path=shop/orders.csv` + `vault_csv action=describe path=shop/orders.csv` (parallel).
> Turn 2: Plan + `vault_csv action=analyze path=shop/orders.csv script="..."`
>   (script filters to 2025, groups by month and by product, prints two tables, validates totals).
> Turn 3: Evaluate the printed report, present formatted answer to user.

> User: "Reconstruct patient 289624's clinical history from `Clinica Junior/289624/`."
>
> Turn 1: `vault_csv action=schema` on all three CSVs.
> Turn 2: `vault_csv action=analyze` joining patient/scheduling/records, printing a timeline.
> Turn 3: Final answer from the printed report.

> User: "Import these 1k rows into the bugs table."
>
> Turn 1: `vault_csv action=schema path=imports/bugs.csv` + `datatable_manage action=view path=data/bugs.md` (parallel).
> Turn 2: `datatable_manage action=import_csv path=data/bugs.md source=imports/bugs.csv mapping={...}`. Done.

