# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Isolated DuckDB execution for dashboard query widgets.

Dashboards can be public and their SQL is written by a user or an agent, so a
keyword denylist is not enough. The isolation here is enforced by DuckDB itself:

1. a brand-new in-memory connection per query;
2. ONLY the files declared in ``source.tables`` are loaded, as real in-memory
   TABLEs (CSV/TSV views are copied, never left lazy: a lazy view would need
   file access after the lock);
3. then external access is switched off and the configuration is locked;
4. only then the user's statement runs, under a wall-clock timeout
   (``interrupt``), a memory limit and a row cap.

Behaviour verified by experiment on duckdb 2.0.1 (do not trust other versions
blindly, re-run ``tests/test_dashboards_sql_sandbox.py`` after an upgrade):

* ``SET enable_external_access=false`` makes read_csv/read_text/read_blob/
  glob/COPY TO/ATTACH/INSTALL fail with "file system operations are disabled",
  and ``LOAD <ext>`` with "Loading external extensions is disabled". This also
  covers http(s) URLs (no httpfs can load).
* ``SET lock_configuration=true`` makes any later ``SET`` fail with "Cannot
  change configuration option ... the configuration has been locked", including
  ``SET enable_external_access=true``. It also freezes ``temp_directory`` and
  ``max_temp_directory_size``, so those are set BEFORE the lock.
* ``SET temp_directory=''`` disables spilling to disk: an over-budget query
  fails with OutOfMemoryException instead of writing temp files.
* ``autoload_known_extensions`` / ``autoinstall_known_extensions`` = false are
  accepted and stop implicit extension loading.
* ``con.interrupt()`` from another thread aborts a running query with
  ``duckdb.InterruptException`` (cancelled within ~1 s in the test).
* NOT blocked by DuckDB itself: ``PRAGMA database_list``, ``CALL
  pragma_version()``, ``duckdb_settings()`` and ``current_setting(...)`` still
  run (harmless metadata, no file/host access), and ``select 1; select 2`` is
  accepted by ``execute``. Those are stopped by the statement check below
  (exactly one statement, of type SELECT) plus the SELECT/WITH regex and the
  denylist in ``widgets.validate_source``: defence in depth, not the sandbox.
"""

from __future__ import annotations

import re
import threading
from typing import Any

MAX_ROWS = 500
TIMEOUT_S = 10.0
MEMORY_LIMIT = "256MB"
THREADS = 2

_SELECT_RE = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)


def _err(msg: str) -> dict[str, Any]:
    return {"error": msg, "columns": [], "rows": [], "row_count": 0}


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _load_tables(con: Any, tables: list[str]) -> str | None:
    """Materialize the declared tables in memory; error message or None.

    Reuses the legacy loader so SQL names stay identical (``Dados/vendas.csv`` ->
    ``dadosvendas``), without changing its behaviour.
    """
    from ..widget_query import TableDef, _load_folder_tables, _materialize_tables

    defs: list[TableDef] = _load_folder_tables("", tables)
    if not defs:
        return "nenhuma tabela declarada pôde ser carregada"
    _materialize_tables(con, defs)
    for d in defs:
        if not d.csv_path:
            continue
        name, tmp = _q(d.sql_name), _q(f"__m_{d.sql_name}")
        try:
            con.execute(f"CREATE TABLE {tmp} AS SELECT * FROM {name}")
        except Exception:  # noqa: BLE001 — unreadable CSV: its view was never created
            continue
        con.execute(f"DROP VIEW {name}")
        con.execute(f"DROP VIEW IF EXISTS {_q(f'__{d.sql_name}_raw')}")
        con.execute(f"ALTER TABLE {tmp} RENAME TO {name}")
    return None


def _lock(con: Any) -> None:
    # Order matters: temp_directory is frozen by lock_configuration.
    for stmt in (
        "SET temp_directory=''",
        "SET autoload_known_extensions=false",
        "SET autoinstall_known_extensions=false",
        "SET enable_external_access=false",
        "SET lock_configuration=true",
    ):
        con.execute(stmt)


def run_query(
    tables: list[str],
    sql: str,
    *,
    max_rows: int = MAX_ROWS,
    timeout_s: float = TIMEOUT_S,
    memory_limit: str = MEMORY_LIMIT,
) -> dict[str, Any]:
    """Run one read-only statement over the declared vault tables, sandboxed.

    Never raises: failures come back as ``{"error": ...}`` like the legacy runner.
    """
    import duckdb

    if not isinstance(sql, str) or not sql.strip():
        return _err("sql is required")
    if not _SELECT_RE.match(sql):
        return _err("only SELECT / WITH queries are allowed")

    con = duckdb.connect(database=":memory:")
    try:
        try:
            stmts = con.extract_statements(sql)
        except Exception as exc:  # noqa: BLE001
            return _err(str(exc))
        if len(stmts) != 1 or stmts[0].type != duckdb.StatementType.SELECT:
            return _err("only a single SELECT / WITH statement is allowed")

        con.execute(f"SET memory_limit='{memory_limit}'")
        con.execute(f"SET threads={int(THREADS)}")
        try:
            msg = _load_tables(con, tables)
        except Exception as exc:  # noqa: BLE001
            return _err(str(exc))
        if msg:
            return _err(msg)
        _lock(con)

        timed_out = threading.Event()

        def _cancel() -> None:
            timed_out.set()
            con.interrupt()

        timer = threading.Timer(timeout_s, _cancel)
        timer.daemon = True
        timer.start()
        try:
            rel = con.execute(f"SELECT * FROM (\n{sql}\n) AS __wq LIMIT {int(max_rows) + 1}")
            names = [d[0] for d in rel.description]
            cols = [{"name": n, "type": str(d[1])} for n, d in zip(names, rel.description)]
            raw = rel.fetchall()
        except Exception as exc:  # noqa: BLE001
            if timed_out.is_set():
                return _err(f"consulta excedeu o tempo limite ({timeout_s:g}s)")
            return _err(str(exc))
        finally:
            timer.cancel()
        rows = raw[:max_rows]
        return {
            "columns": cols,
            "rows": [dict(zip(names, r)) for r in rows],
            "row_count": len(rows),
            "truncated": len(raw) > max_rows,
        }
    finally:
        con.close()
