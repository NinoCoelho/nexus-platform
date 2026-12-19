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

## Whisper + llama.cpp (2026-12-19)

Audio: 65.7 s synthetic English clip (macOS `say`), faster-whisper int8, `cpu_threads=6`, vad_filter, language=en.
All runs returned the same 195 words.

| Model / beam | Mac arm64 RTF | garoupa RTF (6-CPU cap) |
|---|---|---|
| base, beam 5 | 0.036 | 0.104 |
| base, beam 1 | 0.019 | 0.074 |
| small, beam 5 | 0.095 | 0.277 |
| small, beam 1 | 0.050 | 0.214 |

llama-bench, Qwen3-4B Q4_K_M (identical file, sha256 f6f85177...), same binary family
(Mac brew build 13368 with Metal+BLAS; garoupa b13501 ubuntu-x64 CPU):

| Host | threads | pp512 t/s | tg64 t/s |
|---|---|---|---|
| Mac (Metal) | 6 | 1661 | 133 |
| garoupa (CPU) | 3 | 16.5 | 4.2 |
| garoupa (CPU) | 6 | 26.0 | 5.4 |

Notes: garoupa generation is memory-bandwidth bound (3->6 threads gave only +29%), so MoE models with small active
parameter counts are the realistic local-LLM option there; a 4B dense model is too slow for interactive chat.
Not measured: 12 threads without the cap, MoE models, llama-server parallel slots.
llama.cpp release naming changed: Linux CPU asset is `llama-bNNNNN-bin-ubuntu-x64.tar.gz` and
`/releases/latest` now returns a `v1.2.0` entry with no binaries (check `binary_update.py`).

## DuckDB Parquet cache: before/after (2026-12-19)

Change: `vault_csv._register` points the `t` view at a Parquet copy of the CSV (keyed by path+mtime_ns+size, files
>= 1 MB, `~/.nexus-platform/cache/csv-parquet/`, LRU-pruned to 200 files / 2 GB, falls back to the CSV on any error).
Measured through `vault_csv.csv_query` / `csv_sample` on a 200k-row CSV (bench2.py).

| Metric | Mac before | Mac after | garoupa before | garoupa after |
|---|---|---|---|---|
| csv_query, warm p50 | 145 ms | 15 ms | 672 ms | 84 ms |
| csv_query, first call | 152 ms | 68 ms | 1006 ms | 383 ms |
| csv_sample head, p50 | 23 ms | 8 ms | 96 ms | 40 ms |

## FTS5: tried and reverted

WAL + schema-once + synchronous=NORMAL gave only ~5% on garoupa (index 6.3 -> 6.0 ms/doc, search 13.7 -> 11.5 ms),
so the per-doc cost is not fsync. The earlier 36 s "index 5000 notes" figure came from calling `index_path` per note
(`rebuild_from_disk` already uses one transaction). My synthetic 16-word vocabulary made every document match every
query, exaggerating search cost: with a realistic vocabulary search p50 is 0.6 ms. `index_path` cost grows with index
size (0.78 -> 1.86 ms/doc from 500 to 6000 docs), consistent with `DELETE ... WHERE path = ?` scanning an UNINDEXED
column. Not worth changing now; if it ever matters, delete by rowid stored in `file_meta`.
