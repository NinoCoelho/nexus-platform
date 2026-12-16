# data-scripting - failure recovery

## Failure recovery — concrete rules

### `vault_csv` returns `ModuleNotFoundError`

Almost always `pytz` on a TZ-aware timestamp. Treat as **permanent fail** — pivot once.

- Pivot: `vault_csv action=query` with `CAST(col AS VARCHAR)` to bypass the timezone parser.
- Or: `vault_csv action=analyze` — pandas reads timestamps as strings by default.

Do **not** retry the same `vault_csv` call expecting it to start working.

### `terminal unavailable: handler not wired`

Often transient. Recovery:

1. Retry once with `terminal command='echo ok'`.
2. If that succeeds → re-issue.
3. If it fails again → use `vault_csv` / `datatable_manage` tools instead.

### `analyze` script error

Read the `error` field in the response. Common causes:
- KeyError: column name mismatch (check schema from step 1)
- TypeError: data type mismatch (use `pd.to_numeric` or explicit casts)
- Timeout: script too complex — break into smaller steps

Fix and re-run. Two strikes → switch to `query` with SQL or `terminal`.

### `vault_csv query` SQL error

DuckDB error messages name the column. Read the error, inspect with `action=schema`, retry once with the fix. If it fails again, switch to `analyze`.

### Sub-agent context limit

Caused by sub-agent re-fetching schema. Fix at spawn time:
- Stage inputs **inside the vault**.
- Include the target table schema **verbatim** in the sub-agent prompt.
- Tell the sub-agent exactly one thing: "call `add_rows` once with the JSON below, then return the row count".
