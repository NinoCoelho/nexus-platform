# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tiny SQLite base class for Nexus stores.

Each store creates its own DB file under ``~/.nexus-platform/`` with the same
boilerplate: ``mkdir -p``, ``connect``, ``PRAGMA journal_mode=WAL``,
``CREATE TABLE IF NOT EXISTS``, ``commit``. This mixin removes that
repetition.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path


class LockedCursor(sqlite3.Cursor):
    """Cursor whose fetches also take the connection lock.

    ``conn.execute(...).fetchone()`` is two steps: the lock only covered the
    first, so another thread's execute/commit on the shared connection could
    interleave with the fetch and make it return ``None`` (a row that exists)
    or raise ``InterfaceError``.
    """

    def fetchone(self):
        with self.connection.lock:
            return super().fetchone()

    def fetchmany(self, *a, **k):
        with self.connection.lock:
            return super().fetchmany(*a, **k)

    def fetchall(self):
        with self.connection.lock:
            return super().fetchall()

    def __next__(self):
        with self.connection.lock:
            return super().__next__()


class LockedConnection(sqlite3.Connection):
    """``check_same_thread=False`` connection serialised by a re-entrant lock.

    Stores are called through ``asyncio.to_thread`` from several worker
    threads; every execute/commit/rollback takes ``self.lock``. Code that needs
    several statements to be one atomic transaction wraps them in
    ``with conn.lock:`` (re-entrant, so the inner calls still work).
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.lock = threading.RLock()

    def cursor(self, factory=LockedCursor):
        return super().cursor(factory)

    def execute(self, *a, **k):
        with self.lock:
            return self.cursor().execute(*a, **k)

    def executemany(self, *a, **k):
        with self.lock:
            return super().executemany(*a, **k)

    def executescript(self, *a, **k):
        with self.lock:
            return super().executescript(*a, **k)

    def commit(self):
        with self.lock:
            return super().commit()

    def rollback(self):
        with self.lock:
            return super().rollback()


def connect_locked(db_path: str | Path) -> LockedConnection:
    return sqlite3.connect(str(db_path), check_same_thread=False, factory=LockedConnection)  # type: ignore[return-value]


class SqliteStore:
    """Base class that handles DB bootstrap.

    Subclasses set ``_SCHEMA`` (a string of SQL DDL) and call
    ``super().__init__(db_path)``. The connection is available as
    ``self._db``.
    """

    _SCHEMA: str = ""

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = connect_locked(db_path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        if self._SCHEMA:
            self._db.executescript(self._SCHEMA)
        self._db.commit()

    def close(self) -> None:
        try:
            self._db.close()
        except Exception:
            pass
