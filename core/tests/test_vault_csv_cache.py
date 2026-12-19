# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Parquet cache behind ``vault_csv._register``: same answers, reused, invalidated."""

import duckdb
import pytest

from platform_core import home, vault_csv


@pytest.fixture
def vault_home(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(tmp_path / "vault"))
    home.set_user_home(tmp_path)
    (tmp_path / "vault").mkdir()
    yield tmp_path
    home.set_user_home(None)


def _write_csv(root, name, rows):
    p = root / "vault" / name
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write("id,cat,val,note\n")
        for i in range(rows):
            f.write(f"{i},c{i % 5},{i * 0.5},ação {i}\n")
    return p


def _big(monkeypatch):
    monkeypatch.setattr(vault_csv, "_PARQUET_MIN_BYTES", 1)


def test_small_file_skips_cache(vault_home):
    _write_csv(vault_home, "s.csv", 20)
    vault_csv.csv_schema("s.csv")
    assert not list(home.csv_cache_dir().glob("*.parquet")) if home.csv_cache_dir().exists() else True


def test_cached_results_match_direct_csv(vault_home, monkeypatch):
    _write_csv(vault_home, "d.csv", 500)
    sql = "SELECT cat, count(*) AS n, sum(val) AS s FROM t GROUP BY cat ORDER BY cat"
    direct = vault_csv.csv_query("d.csv", sql)  # below threshold: direct CSV
    _big(monkeypatch)
    cached = vault_csv.csv_query("d.csv", sql)
    assert len(list(home.csv_cache_dir().glob("*.parquet"))) == 1
    assert cached["columns"] == direct["columns"]
    assert cached["data"] == direct["data"]
    assert vault_csv.csv_schema("d.csv")["columns"] == [
        {"name": "id", "type": "BIGINT"}, {"name": "cat", "type": "VARCHAR"},
        {"name": "val", "type": "DOUBLE"}, {"name": "note", "type": "VARCHAR"},
    ]


def test_second_call_reuses_parquet_and_keeps_row_order(vault_home, monkeypatch):
    _big(monkeypatch)
    _write_csv(vault_home, "d.csv", 100)
    vault_csv.csv_sample("d.csv", "head", 3)
    files = list(home.csv_cache_dir().glob("*.parquet"))
    mtime = files[0].stat().st_mtime_ns
    tail = vault_csv.csv_sample("d.csv", "tail", 2)
    assert list(home.csv_cache_dir().glob("*.parquet")) == files
    assert files[0].stat().st_mtime_ns >= mtime
    assert [r["id"] for r in tail["rows"]] == [99, 98]


def test_editing_csv_invalidates_cache(vault_home, monkeypatch):
    _big(monkeypatch)
    _write_csv(vault_home, "d.csv", 10)
    assert vault_csv.csv_schema("d.csv")["row_count"] == 10
    _write_csv(vault_home, "d.csv", 25)
    assert vault_csv.csv_schema("d.csv")["row_count"] == 25
    assert len(list(home.csv_cache_dir().glob("*.parquet"))) == 2


def test_cache_failure_falls_back_to_csv(vault_home, monkeypatch):
    _big(monkeypatch)
    _write_csv(vault_home, "d.csv", 10)
    monkeypatch.setattr(home, "csv_cache_dir", lambda: vault_home / "vault" / "d.csv" / "nope")
    assert vault_csv.csv_schema("d.csv")["row_count"] == 10


def test_prune_respects_file_cap(vault_home, monkeypatch):
    _big(monkeypatch)
    monkeypatch.setattr(vault_csv, "_PARQUET_CACHE_MAX_FILES", 2)
    for n in (5, 6, 7, 8):
        _write_csv(vault_home, "d.csv", n)
        vault_csv.csv_schema("d.csv")
    assert len(list(home.csv_cache_dir().glob("*.parquet"))) <= 2
    assert not list(home.csv_cache_dir().glob("*.tmp"))
