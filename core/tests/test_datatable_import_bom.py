"""A CSV with a BOM (Excel export) must keep its first column."""

from __future__ import annotations

import platform_core.vault as vault_module
from platform_core import vault_datatable
from platform_core.tools.datatable_tool import _import_csv_to_rows


def test_bom_does_not_eat_the_first_column(tmp_path, monkeypatch):
    monkeypatch.setattr(vault_module, "_VAULT_ROOT", tmp_path)
    vault_datatable.create_table("t.md", {"fields": [{"name": "chave", "kind": "text"}]})
    (tmp_path / "x.csv").write_text("\ufeffchave\na-1\n", encoding="utf-8")
    rows, total, _ = _import_csv_to_rows("x.csv", "t.md", {})
    assert rows == [{"chave": "a-1"}] and total == 1
