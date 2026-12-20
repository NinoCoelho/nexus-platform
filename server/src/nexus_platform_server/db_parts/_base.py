# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Connection mechanics shared by every store mixin.

One connection PER THREAD (FastAPI runs sync handlers in a threadpool; a shared
connection raises sqlite3.InterfaceError), WAL + busy_timeout for parallel
readers, and a reentrant ``write_lock`` that serializes every write.
"""

from __future__ import annotations

import datetime as _dt
import sqlite3
import threading
from pathlib import Path


def dt_now_minus_days(days: int) -> str:
    return (_dt.datetime.now(_dt.UTC) - _dt.timedelta(days=days)).isoformat()


def now_iso() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat()


class StoreBase:
    """Owns the db path, the per-thread connection and the write lock."""

    _db_path: Path
    _local: threading.local
    write_lock: threading.RLock
    _routing_pruned_at: float

    def _init_connection_state(self, db_path: Path) -> None:
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        # Reentrant (engine calls put under lock) and per thread: FastAPI runs
        # sync handlers in the threadpool — one connection PER THREAD avoids
        # sqlite3.InterfaceError from a shared connection. WAL + busy_timeout
        # give parallel readers; the RLock keeps writes serialized.
        self.write_lock = threading.RLock()
        # monotonic time of the last audit-trail prune. -inf, not 0.0: monotonic() counts from
        # boot, so on a host up for < 1h `now - 0.0` would skip the very first prune.
        self._routing_pruned_at = float("-inf")

    def _ensure_column(self, table: str, column: str, decl: str) -> None:
        cols = {
            str(r["name"])
            for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in cols:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


    @property
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn
