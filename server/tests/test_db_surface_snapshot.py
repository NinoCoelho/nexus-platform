"""Characterization: PlatformStore public surface + full DDL must not drift.

Regenerate deliberately with ``UPDATE_DB_SNAPSHOT=1`` only when a schema/API
change is intended (never during a pure refactor).
"""

from __future__ import annotations

import inspect
import json
import os
from pathlib import Path

from nexus_platform_server import db as dbmod
from nexus_platform_server.db import PlatformStore

SNAP = Path(__file__).parent / "snapshots" / "db_surface.json"


def _current(tmp_path: Path) -> dict:
    methods = {}
    for name, member in inspect.getmembers(PlatformStore):
        if name.startswith("_") or not callable(member):
            continue
        # other tests may monkeypatch the class; only pin the store's own API
        if not getattr(member, "__module__", "").startswith("nexus_platform_server.db"):
            continue
        methods[name] = str(inspect.signature(member))
    store = PlatformStore(tmp_path / "p.db")
    rows = store._conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE sql IS NOT NULL ORDER BY type, name"
    ).fetchall()
    ddl = [[r["type"], r["name"], r["tbl_name"], r["sql"]] for r in rows]
    cols = {}
    for r in rows:
        if r["type"] == "table":
            cols[r["name"]] = [
                list(map(str, tuple(c)))
                for c in store._conn.execute(f"PRAGMA table_info({r['name']})").fetchall()
            ]
    return {
        "methods": methods,
        "ddl": ddl,
        "columns": cols,
        "module_names": sorted(
            n for n in ("USAGE_STRATEGY", "USAGE_UPSTREAM", "USAGE_SESSION",
                        "ROUTING_RETENTION_DAYS", "PlatformStore") if hasattr(dbmod, n)
        ),
    }


def test_db_surface_and_ddl_unchanged(tmp_path: Path) -> None:
    cur = _current(tmp_path)
    if os.environ.get("UPDATE_DB_SNAPSHOT"):
        SNAP.write_text(json.dumps(cur, indent=1, sort_keys=True) + "\n")
    expected = json.loads(SNAP.read_text())
    assert cur == expected
