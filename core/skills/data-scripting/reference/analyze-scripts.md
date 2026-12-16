# data-scripting - analyze scripts

## The `analyze` action — writing effective scripts

### Template

```python
# Validate input matches expectations from step 1
assert_row_count(min=1)
print(f"Rows: {len(t)}, Columns: {list(t.columns)}")

# Core analysis
result = t.groupby('category').agg(
    count=('id', 'count'),
    total=('amount', 'sum'),
).reset_index()
print("## Results")
print(result.to_markdown(index=False))

# Cross-validation
print(f"Validation: total rows={len(t)}, grouped sum={result['count'].sum()}")
```

### Rules

1. **Always start with validation** — `assert_row_count` or a manual check against the count from `schema`.
2. **Always print your results** — unprinted computations are lost.
3. **Keep it focused** — one script does one analysis. If you need a second angle, make a second `analyze` call.
4. **Handle messy data** — use `pd.to_numeric(..., errors='coerce')` for numeric columns that might have strings.
5. **Don't import extra libraries** — only `duckdb`, `pandas`, `numpy` are available. If you need something else, use `terminal` instead.
