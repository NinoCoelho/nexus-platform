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
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class LockedCursor(sqlite3.Cursor):
    """Cursor that reads its whole result inside ``execute``, under the connection lock.

    ``conn.execute(...).fetchall()`` is two steps. With a lock on each one, another thread could
    still write in between: the read then mixed old and new rows, lost a row that exists or
    raised ``InterfaceError``.
    """

    _rows: deque = deque()

    def execute(self, *a, **k):
        with self.connection.lock:
            super().execute(*a, **k)
            self._rows = deque(super().fetchall()) if self.description else deque()
        return self

    def fetchone(self):
        return self._rows.popleft() if self._rows else None

    def fetchmany(self, size: int | None = None):
        n = self.arraysize if size is None else size
        return [self._rows.popleft() for _ in range(min(n, len(self._rows)))]

    def fetchall(self):
        rows, self._rows = list(self._rows), deque()
        return rows

    def __iter__(self):
        return self

    def __next__(self):
        if not self._rows:
            raise StopIteration
        return self._rows.popleft()


class LockedConnection(sqlite3.Connection):
    """``check_same_thread=False`` connection serialised by a re-entrant lock.

    Stores are called through ``asyncio.to_thread`` from several worker
    threads; every execute/commit/rollback takes ``self.lock``. Code that needs
    several statements to be one atomic transaction wraps them in
    ``with conn.atomic():`` (re-entrant, so the inner calls still work).
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.lock = threading.RLock()

    def cursor(self, factory=LockedCursor):
        return super().cursor(factory)

    def execute(self, *a, **k):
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

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Other threads neither see nor commit a half-done write; an error undoes it.

        Never ``await`` or do network calls inside. The block commits by itself.
        """
        with self.lock:
            try:
                yield
            except BaseException:
                self.rollback()
                raise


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
