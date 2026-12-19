# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Widget SQL can JOIN across tables through ref fields (they hold `_id`)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import platform_core.vault as vault
from platform_core.tools.datatable_tool import handle_datatable_tool
from platform_core.widget_query import execute_widget_query


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    return tmp_path


def _dt(**args) -> dict:
    out = json.loads(handle_datatable_tool(args))
    assert out.get("ok") is True, out
    return out


def test_join_on_ref_id(root: Path) -> None:
    _dt(action="create_table", path="apps/v/clientes.md",
        schema={"fields": [{"name": "nome", "kind": "text"}, {"name": "cidade", "kind": "text"}]})
    _dt(action="add_rows", path="apps/v/clientes.md",
        rows=[{"nome": "Ana", "cidade": "Recife"}, {"nome": "Bruno", "cidade": "Olinda"}])
    from platform_core import vault_datatable
    rows = vault_datatable.read_table("apps/v/clientes.md")["rows"]
    ids = {r["nome"]: r["_id"] for r in rows}
    _dt(action="create_table", path="apps/v/pedidos.md", schema={"fields": [
        {"name": "cliente", "kind": "ref", "target_table": "./clientes.md", "cardinality": "one"},
        {"name": "valor", "kind": "number"}]})
    _dt(action="add_rows", path="apps/v/pedidos.md",
        rows=[{"cliente": ids["Ana"], "valor": 120}, {"cliente": ids["Bruno"], "valor": 80},
              {"cliente": ids["Ana"], "valor": 50}])
    out = execute_widget_query(
        "apps/v",
        "SELECT c.cidade AS cidade, SUM(p.valor) AS total FROM pedidos p "
        "JOIN clientes c ON p.cliente = c._id GROUP BY 1 ORDER BY 2 DESC",
        ["pedidos.md", "clientes.md"],
    )
    assert not out.get("error"), out
    assert [(r["cidade"], r["total"]) for r in out["rows"]] == [("Recife", 170.0), ("Olinda", 80.0)]
