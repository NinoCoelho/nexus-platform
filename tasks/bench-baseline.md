# Baseline microbenchmarks (2026-12-19)

Script: synthetic 5000-note vault, same `bench.py` on both hosts. garoupa ran capped (6 CPUs, 24 GB, nice 10).
Code under test on garoupa: main @ 5372a12.

| Metric | Mac arm64 (16 cpu) | garoupa x64 (capped) |
|---|---|---|
| FTS5 index 5000 notes | 6.9 s | 36.1 s |
| FTS5 search p50 / p95 | 3.6 / 3.7 ms | 14.3 / 19.0 ms |
| DuckDB per-call CSV (200k rows) p50 | 44 ms | 211 ms |
| DuckDB per-call Parquet p50 | 8 ms | 47 ms |
| DuckDB reused table p50 | 1.5 ms | 9 ms |
| fastembed bge-small docs/s | 56 | 7.7 (threads=6) |
| fastembed single query | 18 ms | 221 ms |

fastembed threads on garoupa under a 6-CPU quota: 1->1.7, 3->4.4, 6->7.7, 12->5.2 docs/s (oversubscription hurts).
Live instance /healthz stayed 200 and load < 2 throughout.

Findings: DuckDB Parquet cache gives ~5x per call; reusing the table ~30x. Embedding is the expensive part on garoupa,
so hybrid search must embed incrementally in the background (query embedding ~0.2 s is fine). FTS index_path
commits per document (likely fsync-bound): batch it.
