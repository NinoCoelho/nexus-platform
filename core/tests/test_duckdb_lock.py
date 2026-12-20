# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""User/agent SQL must not read or write host files (read_text, COPY TO, ATTACH, ...)."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

import platform_core.vault as vault
from platform_core import home, vault_csv
from platform_core.duckdb_lock import lock_in_memory, lock_to_paths
from platform_core.tools.datatable_tool import _run_datatable_query
from platform_core.widget_query import execute_widget_query

_SECRET = "TOP-SECRET-HOST-FILE"

_ESCAPES = (
    "SELECT * FROM read_text('{p}')",
    "SELECT * FROM read_csv('{p}', header=false, columns={{'a': 'VARCHAR'}})",
    "SELECT * FROM glob('{d}/*')",
    "COPY (SELECT 1) TO '{d}/dropped.csv'",
    "ATTACH '{d}/x.db'",
    "SET enable_external_access=true",
)


@pytest.fixture
def secret(tmp_path: Path) -> Path:
    d = tmp_path / "outside"
    d.mkdir()
    p = d / "secret.txt"
    p.write_text(_SECRET, encoding="utf-8")
    return p


def _fmt(sql: str, secret: Path) -> str:
    return sql.format(p=secret.as_posix(), d=secret.parent.as_posix())


def test_lock_in_memory_blocks_every_escape(secret: Path) -> None:
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE t AS SELECT 1 AS a")
    lock_in_memory(con)
    assert con.execute("SELECT a FROM t").fetchall() == [(1,)]
    for tpl in _ESCAPES:
        with pytest.raises(duckdb.Error):
            con.execute(_fmt(tpl, secret))
    assert not (secret.parent / "dropped.csv").exists()


def test_lock_to_paths_keeps_only_allowed_files(tmp_path: Path, secret: Path) -> None:
    ok = tmp_path / "ok.csv"
    ok.write_text("a,b\n1,2\n", encoding="utf-8")
    con = duckdb.connect(":memory:")
    con.execute(f"CREATE VIEW t AS SELECT * FROM read_csv_auto('{ok.as_posix()}')")
    lock_to_paths(con, files=[ok])
    assert con.execute("SELECT * FROM t").fetchall() == [(1, 2)]
    for tpl in _ESCAPES:
        with pytest.raises(duckdb.Error):
            con.execute(_fmt(tpl, secret))


@pytest.fixture
def vault_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(tmp_path / "vault"))
    home.set_user_home(tmp_path)
    (tmp_path / "vault").mkdir()
    yield tmp_path
    home.set_user_home(None)


def test_csv_query_reads_its_file_but_not_the_host(vault_home: Path, secret: Path) -> None:
    (vault_home / "vault" / "d.csv").write_text("id,v\n1,10\n2,20\n", encoding="utf-8")
    ok = vault_csv.csv_query("d.csv", "SELECT sum(v) AS s FROM t")
    assert ok["data"] == [[30]]
    for tpl in _ESCAPES[:4]:  # COPY is refused earlier, by the SELECT-only guard
        with pytest.raises((duckdb.Error, ValueError)):
            vault_csv.csv_query("d.csv", _fmt(tpl, secret))


def test_csv_query_parquet_cache_still_readable(
    vault_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vault_csv, "_PARQUET_MIN_BYTES", 1)
    (vault_home / "vault" / "p.csv").write_text("id,v\n1,10\n2,20\n", encoding="utf-8")
    out = vault_csv.csv_query("p.csv", "SELECT count(*) AS n FROM t")
    assert out["data"] == [[2]]
    assert list(home.csv_cache_dir().glob("*.parquet"))


def test_datatable_query_cannot_read_host(secret: Path) -> None:
    tbl = {"schema": {"fields": [{"name": "a", "kind": "text"}]}, "rows": [{"a": "x"}]}
    assert "x" in str(_run_datatable_query(tbl, "SELECT a FROM t"))
    with pytest.raises(duckdb.Error):
        _run_datatable_query(tbl, _fmt(_ESCAPES[0], secret))


def test_widget_query_cannot_read_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, secret: Path
) -> None:
    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    from platform_core.tools.datatable_tool import handle_datatable_tool
    import json

    json.loads(handle_datatable_tool({
        "action": "create_table", "path": "apps/v/a.md",
        "schema": {"fields": [{"name": "n", "kind": "text"}]},
    }))
    handle_datatable_tool({"action": "add_rows", "path": "apps/v/a.md", "rows": [{"n": "x"}]})
    good = execute_widget_query("apps/v", "SELECT count(*) AS c FROM a", ["a.md"])
    assert not good.get("error"), good
    out = execute_widget_query("apps/v", _fmt(_ESCAPES[0], secret), ["a.md"])
    assert out.get("error") and _SECRET not in str(out)
    assert out["rows"] == []
