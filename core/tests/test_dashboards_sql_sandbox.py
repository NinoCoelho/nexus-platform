# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""SQL sandbox for dashboard query widgets: attacks must fail INSIDE the sandbox.

``run_query`` is called directly, so neither ``validate_source``'s denylist nor
the widget layer is involved: only the SELECT/statement check and DuckDB's own
locked-down connection stand between the query and the host.
"""

from __future__ import annotations

import pytest

from platform_core import vault_datatable
from platform_core.dashboards import sql_sandbox as sb
from platform_core.dashboards import widgets as reg

SECRET = "SEGREDO-NAO-DECLARADO"


@pytest.fixture
def vault(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    (v / "Dados").mkdir(parents=True)
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(v))
    (v / "Dados" / "vendas.csv").write_text(
        "regiao,valor,dia\nsul,10,2025-01-05\nnorte,20,2025-02-10\nsul,5,2025-02-11\n", encoding="utf-8")
    (v / "clientes.csv").write_text("regiao,nome\nsul,Ana\nnorte,Bia\n", encoding="utf-8")
    (v / "segredo.csv").write_text(f"k,v\na,{SECRET}\n", encoding="utf-8")
    (v / "segredo.md").write_text(SECRET, encoding="utf-8")
    vault_datatable.create_table("pedidos.md", {"fields": [{"name": "item", "kind": "text"}, {"name": "qtd", "kind": "number"}]})
    vault_datatable.add_row("pedidos.md", {"item": "a", "qtd": 3})
    return v


def run(sql, *tables, **kw):
    return sb.run_query(list(tables or ["Dados/vendas.csv"]), sql, **kw)


def assert_blocked(res):
    assert res.get("error"), res
    assert res["rows"] == [] and SECRET not in repr(res)


# ---------------------------------------------------------------- attacks

@pytest.mark.parametrize("sql", [
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM read_csv_auto('/etc/hosts')",
    "SELECT * FROM '/etc/hosts'",
    "SELECT * FROM \"/etc/hosts\"",
    "SELECT * FROM glob('/*')",
    "SELECT * FROM read_text('/etc/hosts')",
    "SELECT * FROM read_blob('/etc/hosts')",
    "SELECT * FROM read_parquet('/etc/hosts')",
    "SELECT * FROM read_json('/etc/hosts')",
    "SELECT * FROM read_csv('http://example.com/a.csv')",
    "SELECT * FROM read_csv('https://example.com/a.csv')",
    "SELECT * FROM 'http://example.com/a.csv'",
    "WITH x AS (SELECT * FROM read_text('/etc/hosts')) SELECT * FROM x",
    "SELECT (SELECT content FROM read_text('/etc/hosts'))",
    "SELECT getenv('HOME')",
    "SELECT * FROM sniff_csv('/etc/hosts')",
])
def test_file_and_url_access_blocked(vault, sql):
    assert_blocked(run(sql))


def test_undeclared_vault_file_not_readable(vault):
    # by absolute path, relative path and by table name
    for sql in (
        f"SELECT * FROM read_csv('{vault}/segredo.csv')",
        "SELECT * FROM read_csv('segredo.csv')",
        f"SELECT * FROM read_text('{vault}/segredo.md')",
        "SELECT * FROM segredo",
        f"SELECT * FROM '{vault}/segredo.csv'",
    ):
        assert_blocked(run(sql))


@pytest.mark.parametrize("sql", [
    "COPY (SELECT 1) TO '/tmp/nx_sandbox_out.csv'",
    "COPY dadosvendas TO '/tmp/nx_sandbox_out.csv'",
    "ATTACH '/tmp/nx_sandbox.db'",
    "INSTALL httpfs",
    "LOAD httpfs",
    "SET enable_external_access=true",
    "SET lock_configuration=false",
    "PRAGMA database_list",
    "CALL pragma_version()",
    "EXPORT DATABASE '/tmp/nx_sandbox_exp'",
    "CREATE TABLE x AS SELECT 1",
    "DROP TABLE dadosvendas",
    "SELECT 1; SELECT 2",
    "SELECT 1; SET enable_external_access=true",
    "SELECT 1; COPY (SELECT 1) TO '/tmp/nx_sandbox_out.csv'",
])
def test_non_select_and_multi_statement_rejected(vault, sql):
    assert_blocked(run(sql))
    import os
    assert not os.path.exists("/tmp/nx_sandbox_out.csv") and not os.path.exists("/tmp/nx_sandbox.db")


def test_sandbox_blocks_without_statement_check(vault):
    """Prove DuckDB itself (not our SELECT check) blocks files, writes and re-enabling access.

    Opens the same locked-down connection the sandbox builds and runs raw statements.
    """
    import duckdb

    con = duckdb.connect(":memory:")
    sb._lock(con)
    for stmt in (
        "SET enable_external_access=true",
        "SELECT * FROM read_csv('/etc/hosts')",
        "SELECT * FROM glob('/*')",
        "SELECT * FROM read_text('/etc/hosts')",
        "COPY (SELECT 1) TO '/tmp/nx_sandbox_raw.csv'",
        "ATTACH '/tmp/nx_sandbox_raw.db'",
        "INSTALL httpfs",
        "LOAD httpfs",
        "SET temp_directory='/tmp'",
    ):
        with pytest.raises(duckdb.Error):
            con.execute(stmt)
    con.close()


def test_union_with_user_text_cannot_reach_other_tables(vault):
    res = run("SELECT * FROM clientes", "Dados/vendas.csv")
    assert_blocked(res)


# ------------------------------------------------------------- legitimate

def test_aggregation_and_naming(vault):
    res = run("SELECT regiao, SUM(valor) AS total FROM dadosvendas GROUP BY regiao ORDER BY regiao")
    assert res["rows"] == [{"regiao": "norte", "total": 20}, {"regiao": "sul", "total": 15}]
    assert [c["name"] for c in res["columns"]] == ["regiao", "total"]
    assert res["truncated"] is False


def test_join_two_declared_tables(vault):
    res = run(
        "SELECT c.nome, SUM(v.valor) t FROM dadosvendas v JOIN clientes c USING (regiao) "
        "GROUP BY c.nome ORDER BY c.nome",
        "Dados/vendas.csv", "clientes.csv",
    )
    assert res["rows"] == [{"nome": "Ana", "t": 15}, {"nome": "Bia", "t": 20}]


def test_datatable_and_csv_together(vault):
    res = run("SELECT item, qtd FROM pedidos", "pedidos.md", "Dados/vendas.csv")
    assert res["rows"] == [{"item": "a", "qtd": 3.0}]


def test_cte(vault):
    res = run("WITH s AS (SELECT valor FROM dadosvendas) SELECT MAX(valor) AS m FROM s")
    assert res["rows"] == [{"m": 20}]


def test_date_functions(vault):
    res = run("SELECT date_trunc('month', CAST(dia AS DATE)) AS m, SUM(valor) AS t "
              "FROM dadosvendas GROUP BY 1 ORDER BY 1")
    assert [r["t"] for r in res["rows"]] == [10, 25]


def test_empty_result(vault):
    res = run("SELECT * FROM dadosvendas WHERE valor > 1000")
    assert res["rows"] == [] and res["row_count"] == 0 and not res.get("error")
    assert [c["name"] for c in res["columns"]] == ["regiao", "valor", "dia"]


def test_row_limit(vault):
    res = run("SELECT * FROM range(1000)", max_rows=10)
    assert res["row_count"] == 10 and res["truncated"] is True
    assert run("SELECT * FROM range(1000)")["row_count"] == sb.MAX_ROWS


def test_timeout_cancels_expensive_query(vault):
    import time

    t0 = time.time()
    res = run("SELECT count(*) FROM range(100000000000) a, range(1000) b", timeout_s=1)
    assert "tempo limite" in res["error"]
    assert time.time() - t0 < 8


def test_memory_limit(vault):
    res = run("SELECT count(*) FROM (SELECT a, random() r FROM range(300000000) t(a) ORDER BY r)",
              memory_limit="64MB", timeout_s=30)
    assert res.get("error")


def test_connections_are_isolated_between_queries(vault):
    run("SELECT 1")
    assert_blocked(run("SELECT * FROM __wq"))


# ------------------------------------------------- through the widget layer

def test_widget_resolve_uses_sandbox(vault):
    out = reg.resolve("table", {"tables": ["Dados/vendas.csv"], "query": "SELECT SUM(valor) AS t FROM dadosvendas"}, {})
    assert out["ok"] is True and out["rows"] == [{"t": 35}]
    bad = reg.resolve("table", {"tables": ["Dados/vendas.csv"], "query": "SELECT * FROM read_csv('/etc/passwd')"}, {})
    assert bad["ok"] is False
