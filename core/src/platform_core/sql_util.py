# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tiny SQL quoting helpers shared by the DuckDB/SQLite call sites."""

from __future__ import annotations


def quote_ident(name: str) -> str:
    """Quote ``name`` as a SQL identifier (``"`` doubled)."""
    return '"' + name.replace('"', '""') + '"'


def sql_str(s: str) -> str:
    """Quote ``s`` as a SQL string literal (``'`` doubled)."""
    return "'" + s.replace("'", "''") + "'"
