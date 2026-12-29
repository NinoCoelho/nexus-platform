# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``events.db``: events and their deliveries. Times are epoch seconds."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

DONE_STATES = ("ok", "discarded")
_KEEP_DONE_S = 30 * 86400
_KEEP_STUCK_S = 90 * 86400
_COLUMNS = {"state", "attempts", "next_at", "block_key", "error_code", "error", "run_id"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    source     TEXT NOT NULL,
    user_id    TEXT NOT NULL,
    event      TEXT NOT NULL,
    payload    TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    created_at REAL NOT NULL,
    matched_at REAL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    next_at    REAL NOT NULL,
    UNIQUE (user_id, source, dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_events_unmatched ON events(next_at) WHERE matched_at IS NULL;
CREATE TABLE IF NOT EXISTS deliveries (
    id          TEXT PRIMARY KEY,
    event_id    INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    user_id     TEXT NOT NULL,
    workflow_id TEXT NOT NULL,
    state       TEXT NOT NULL DEFAULT 'pending',
    attempts    INTEGER NOT NULL DEFAULT 0,
    next_at     REAL NOT NULL,
    block_key   TEXT,
    error_code  TEXT,
    error       TEXT,
    run_id      TEXT,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    UNIQUE (event_id, workflow_id)
);
CREATE INDEX IF NOT EXISTS idx_deliveries_due ON deliveries(state, next_at);
CREATE INDEX IF NOT EXISTS idx_deliveries_user ON deliveries(user_id, state);
"""


class EventStore:
    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock
        self.on_put: Callable[[], None] | None = None
        self._lock = threading.Lock()
        with closing(self._conn()) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(_SCHEMA)
        path.chmod(0o600)  # event metadata: subjects, senders, file names

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def _read(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        with closing(self._conn()) as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def _write(self, sql: str, *args: Any) -> int:
        with self._lock, closing(self._conn()) as c, c:
            return c.execute(sql, args).rowcount

    # producer ----------------------------------------------------------------------
    def put(self, source: str, user_id: str, event: str, payload: dict[str, Any], dedupe_key: str) -> bool:
        """False = already queued (producers resend until they are told it was taken)."""
        now = self.clock()
        new = self._write(
            "INSERT OR IGNORE INTO events (source, user_id, event, payload, dedupe_key, created_at, next_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            source, user_id, event, json.dumps(payload, ensure_ascii=False), dedupe_key, now, now)
        if new and self.on_put is not None:
            self.on_put()
        return bool(new)

    # matching ----------------------------------------------------------------------
    def due_events(self, limit: int = 500) -> list[dict[str, Any]]:
        rows = self._read("SELECT * FROM events WHERE matched_at IS NULL AND next_at <= ? ORDER BY id LIMIT ?",
                          self.clock(), limit)
        return [{**r, "payload": json.loads(r["payload"])} for r in rows]

    def set_matched(self, event_id: int, user_id: str, workflow_ids: list[str]) -> None:
        now = self.clock()
        with self._lock, closing(self._conn()) as c, c:
            c.executemany(
                "INSERT OR IGNORE INTO deliveries (id, event_id, user_id, workflow_id, next_at, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(uuid.uuid4().hex, event_id, user_id, w, now, now, now) for w in workflow_ids])
            c.execute("UPDATE events SET matched_at=? WHERE id=?", (now, event_id))

    def postpone_event(self, event_id: int, delay_s: float) -> None:
        self._write("UPDATE events SET attempts=attempts+1, next_at=? WHERE id=?", self.clock() + delay_s, event_id)

    # deliveries --------------------------------------------------------------------
    def due_deliveries(self, states: tuple[str, ...], limit: int = 500) -> list[dict[str, Any]]:
        marks = ",".join("?" * len(states))
        rows = self._read(
            f"SELECT d.*, e.source, e.event, e.payload FROM deliveries d JOIN events e ON e.id = d.event_id "
            f"WHERE d.state IN ({marks}) AND d.next_at <= ? ORDER BY d.event_id LIMIT ?",
            *states, self.clock(), limit)
        return [{**r, "payload": json.loads(r["payload"])} for r in rows]

    def update(self, delivery_id: str, *, delay_s: float = 0, **fields: Any) -> None:
        assert set(fields) <= _COLUMNS, fields
        now = self.clock()
        fields.setdefault("next_at", now + delay_s)
        sets = ", ".join(f"{k}=?" for k in fields)
        self._write(f"UPDATE deliveries SET {sets}, updated_at=? WHERE id=?", *fields.values(), now, delivery_id)

    def deliveries(self, user_id: str | None = None) -> list[dict[str, Any]]:
        where = " WHERE user_id=?" if user_id else ""
        return self._read(f"SELECT * FROM deliveries{where} ORDER BY event_id, workflow_id",
                          *((user_id,) if user_id else ()))

    # upkeep ------------------------------------------------------------------------
    def clear_user(self, user_id: str) -> None:
        self._write("DELETE FROM events WHERE user_id=?", user_id)  # deliveries cascade

    def prune(self) -> None:
        """Finished deliveries go after 30 days, stuck ones after 90; then the events left
        with none (their dedupe keys are kept at least 30 days)."""
        now = self.clock()
        marks = ",".join("?" * len(DONE_STATES))
        self._write(f"DELETE FROM deliveries WHERE (state IN ({marks}) AND updated_at < ?) OR created_at < ?",
                    *DONE_STATES, now - _KEEP_DONE_S, now - _KEEP_STUCK_S)
        self._write("DELETE FROM events WHERE created_at < ? AND (matched_at IS NOT NULL OR created_at < ?) "
                    "AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.event_id = events.id)",
                    now - _KEEP_DONE_S, now - _KEEP_STUCK_S)
