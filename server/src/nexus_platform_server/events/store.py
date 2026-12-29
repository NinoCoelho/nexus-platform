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
from datetime import datetime
from pathlib import Path
from typing import Any

DONE_STATES = ("ok", "discarded")
_KEEP_DONE_S = 30 * 86400
_KEEP_STUCK_S = 90 * 86400
_COLUMNS = {"state", "attempts", "next_at", "block_key", "error_code", "error", "run_id", "fresh"}
STATES = ("pending", "running", "waiting", "ok", "failed", "blocked", "discarded")
RETRYABLE = ("failed", "blocked", "discarded")
DISCARDABLE = ("pending", "failed", "blocked")
# keys released only by time: a success says nothing about the others
TIMED = ("rate:", "worker:")
# what a run nobody is watching (a workflow, a schedule) may retry, and how often per entry
AUTO_RETRYABLE = ("failed", "blocked")
MAX_AUTO_RETRIES = 2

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
    fresh       INTEGER NOT NULL DEFAULT 0,
    retried     INTEGER NOT NULL DEFAULT 0,
    auto_retries INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    UNIQUE (event_id, workflow_id)
);
CREATE INDEX IF NOT EXISTS idx_deliveries_due ON deliveries(state, next_at);
CREATE INDEX IF NOT EXISTS idx_deliveries_user ON deliveries(user_id, state);
-- what each worker declared, so cron and webhooks are produced while it is stopped
CREATE TABLE IF NOT EXISTS crons (
    user_id     TEXT NOT NULL,
    workflow_id TEXT NOT NULL,
    schedule    TEXT NOT NULL,
    last_at     REAL,
    PRIMARY KEY (user_id, workflow_id, schedule)
);
CREATE TABLE IF NOT EXISTS webhooks (
    token_sha256 TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL,
    workflow_id  TEXT NOT NULL
);
"""


def _epoch(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class EventStore:
    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.clock = clock
        self.on_put: Callable[[], None] | None = None
        self._lock = threading.Lock()
        with closing(self._conn()) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(_SCHEMA)
            have = {r["name"] for r in c.execute("PRAGMA table_info(deliveries)")}
            for column in ("retried", "auto_retries"):
                if column in have:
                    continue
                try:  # the producer process may be opening the same file
                    c.execute(f"ALTER TABLE deliveries ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
                except sqlite3.OperationalError as e:
                    if "duplicate column" not in str(e):
                        raise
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

    def set_matched(self, event_id: int, user_id: str, workflow_ids: list[str], *,
                    missed: bool = False) -> None:
        """``missed``: recorded as failed, so it only runs if the owner asks."""
        now = self.clock()
        state, code, error = (("failed", "missed", "this time passed while nothing was running") if missed
                              else ("pending", None, None))
        with self._lock, closing(self._conn()) as c, c:
            c.executemany(
                "INSERT OR IGNORE INTO deliveries (id, event_id, user_id, workflow_id, state, error_code, error, "
                "next_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(uuid.uuid4().hex, event_id, user_id, w, state, code, error, now, now, now)
                 for w in workflow_ids])
            c.execute("UPDATE events SET matched_at=? WHERE id=?", (now, event_id))

    def postpone_event(self, event_id: int, delay_s: float) -> None:
        self._write("UPDATE events SET attempts=attempts+1, next_at=? WHERE id=?", self.clock() + delay_s, event_id)

    # declarations --------------------------------------------------------------------
    def declare(self, user_id: str, crons: list[dict[str, Any]], webhooks: list[dict[str, Any]]) -> None:
        """Replace what a user's workflows need. A schedule already known keeps its clock; a
        new one starts from the worker's last run (``last_at``), if it had one."""
        wanted = {(str(c["workflow"]), str(c["schedule"])): c.get("last_at") for c in crons}
        hooks = sorted((str(w["token_sha256"]), user_id, str(w["workflow"])) for w in webhooks)
        with self._lock, closing(self._conn()) as c, c:
            known = {(r["workflow_id"], r["schedule"]) for r in c.execute(
                "SELECT workflow_id, schedule FROM crons WHERE user_id=?", (user_id,))}
            c.executemany("DELETE FROM crons WHERE user_id=? AND workflow_id=? AND schedule=?",
                          [(user_id, *k) for k in known - wanted.keys()])
            c.executemany("INSERT INTO crons (user_id, workflow_id, schedule, last_at) VALUES (?, ?, ?, ?)",
                          [(user_id, *k, _epoch(wanted[k])) for k in wanted.keys() - known])
            current = sorted(tuple(r) for r in c.execute(
                "SELECT token_sha256, user_id, workflow_id FROM webhooks WHERE user_id=?", (user_id,)))
            if current != hooks:
                c.execute("DELETE FROM webhooks WHERE user_id=?", (user_id,))
                c.executemany("INSERT OR REPLACE INTO webhooks VALUES (?, ?, ?)", hooks)

    def crons(self) -> list[dict[str, Any]]:
        return self._read("SELECT * FROM crons ORDER BY user_id, workflow_id, schedule")

    def set_cron_clock(self, user_id: str, workflow_id: str, schedule: str, last_at: float) -> None:
        self._write("UPDATE crons SET last_at=? WHERE user_id=? AND workflow_id=? AND schedule=?",
                    last_at, user_id, workflow_id, schedule)

    def webhook(self, token_sha256: str) -> dict[str, Any] | None:
        rows = self._read("SELECT * FROM webhooks WHERE token_sha256=?", token_sha256)
        return rows[0] if rows else None

    # deliveries --------------------------------------------------------------------
    def due_deliveries(self, states: tuple[str, ...], limit: int = 500) -> list[dict[str, Any]]:
        marks = ",".join("?" * len(states))
        rows = self._read(
            f"SELECT d.*, e.source, e.event, e.payload FROM deliveries d JOIN events e ON e.id = d.event_id "
            f"WHERE d.state IN ({marks}) AND d.next_at <= ? ORDER BY d.event_id LIMIT ?",
            *states, self.clock(), limit)
        return [{**r, "payload": json.loads(r["payload"])} for r in rows]

    def running_workflows(self, user_id: str) -> set[str]:
        return {r["workflow_id"] for r in self._read(
            "SELECT DISTINCT workflow_id FROM deliveries WHERE user_id=? AND state='running'", user_id)}

    def update(self, delivery_id: str, *, delay_s: float = 0, **fields: Any) -> None:
        assert set(fields) <= _COLUMNS, fields
        now = self.clock()
        fields.setdefault("next_at", now + delay_s)
        sets = ", ".join(f"{k}=?" for k in fields)
        self._write(f"UPDATE deliveries SET {sets}, updated_at=? WHERE id=?", *fields.values(), now, delivery_id)

    # queries and operator actions ----------------------------------------------------
    @staticmethod
    def _where(user_id: str | None = None, ids: list[str] | None = None, state: str | None = None,
               workflow_id: str | None = None, block_key: str | None = None, since: float | None = None,
               until: float | None = None, error_code: str | None = None) -> tuple[str, list[Any]]:
        parts, args = ["1=1"], []
        for clause, value in (("d.user_id=?", user_id), ("d.state=?", state), ("d.workflow_id=?", workflow_id),
                              ("d.block_key=?", block_key), ("d.created_at>=?", since), ("d.created_at<=?", until),
                              ("d.error_code=?", error_code)):
            if value is not None and value != "":
                parts.append(clause)
                args.append(value)
        if ids is not None:
            parts.append(f"d.id IN ({','.join('?' * len(ids))})" if ids else "0")
            args += ids
        return " AND ".join(parts), args

    def search(self, *, limit: int = 100, offset: int = 0, **filters: Any) -> list[dict[str, Any]]:
        where, args = self._where(**filters)
        rows = self._read(
            f"SELECT d.*, e.source, e.event, e.payload FROM deliveries d JOIN events e ON e.id = d.event_id "
            f"WHERE {where} ORDER BY d.event_id DESC, d.workflow_id LIMIT ? OFFSET ?", *args, limit, offset)
        return [{**r, "payload": json.loads(r["payload"])} for r in rows]

    def counts(self, user_id: str | None = None) -> dict[str, Any]:
        where, args = self._where(user_id=user_id)
        states = self._read(f"SELECT state, COUNT(*) AS n FROM deliveries d WHERE {where} GROUP BY state", *args)
        blocks = self._read(
            f"SELECT block_key, COUNT(*) AS n FROM deliveries d WHERE {where} AND state='blocked' "
            "GROUP BY block_key ORDER BY n DESC", *args)
        return {"states": {r["state"]: r["n"] for r in states},
                "blocks": [{"block_key": r["block_key"], "count": r["n"]} for r in blocks]}

    def _act(self, sets: str, values: list[Any], allowed: tuple[str, ...], *, extra: str = "",
             extra_args: tuple[Any, ...] = (), **filters: Any) -> int:
        where, args = self._where(**filters)
        marks = ",".join("?" * len(allowed))
        n = self._write(f"UPDATE deliveries AS d SET {sets}, updated_at=? WHERE d.state IN ({marks}) AND {where}{extra}",
                        *values, self.clock(), *allowed, *args, *extra_args)
        if n and self.on_put is not None:
            self.on_put()
        return n

    @staticmethod
    def _auto_limits(caller_workflow: str | None) -> tuple[str, tuple[Any, ...]]:
        """An automatic retry never loops: a few times per entry, and never a workflow's own."""
        extra, args = " AND d.auto_retries < ?", (MAX_AUTO_RETRIES,)
        if caller_workflow:
            extra, args = extra + " AND d.workflow_id != ?", (*args, caller_workflow)
        return extra, args

    def retry(self, *, fresh: bool = False, auto: bool = False, caller_workflow: str | None = None,
              **filters: Any) -> int:
        """Back to ``pending``. Keeps the run (it resumes) unless ``fresh``, which also allows
        repeating a delivery that already finished. The dispatcher runs these one at a time
        per workflow. ``auto``: nobody is watching, so the limits above apply."""
        sets = "state='pending', attempts=0, block_key=NULL, error_code=NULL, error=NULL, next_at=?, fresh=?, retried=1"
        values = [self.clock(), int(fresh and not auto)]
        if auto:
            extra, extra_args = self._auto_limits(caller_workflow)
            return self._act(sets + ", auto_retries=auto_retries+1", values, AUTO_RETRYABLE,
                             extra=extra, extra_args=extra_args, **filters)
        return self._act(sets, values, (*RETRYABLE, "ok") if fresh else RETRYABLE, **filters)

    def discard(self, **filters: Any) -> int:
        return self._act("state='discarded', block_key=NULL, next_at=?", [self.clock()], DISCARDABLE, **filters)

    def affected(self, action: str, *, fresh: bool = False, auto: bool = False,
                 caller_workflow: str | None = None, **filters: Any) -> list[dict[str, Any]]:
        """What ``retry``/``discard`` with these arguments would change, changing nothing."""
        extra, extra_args = "", ()
        if action == "discard":
            allowed = DISCARDABLE
        elif auto:
            allowed, (extra, extra_args) = AUTO_RETRYABLE, self._auto_limits(caller_workflow)
        else:
            allowed = (*RETRYABLE, "ok") if fresh else RETRYABLE
        where, args = self._where(**filters)
        marks = ",".join("?" * len(allowed))
        return self._read(f"SELECT d.id, d.workflow_id, d.error_code, d.state FROM deliveries d "
                          f"WHERE d.state IN ({marks}) AND {where}{extra} ORDER BY d.event_id",
                          *allowed, *args, *extra_args)

    def release(self, prefix: str, user_id: str | None = None) -> None:
        """The condition behind ``prefix`` may be gone: look at those now. They keep their key,
        so one is tried first and the rest follow only if it works."""
        where = "state='blocked' AND substr(block_key, 1, ?) = ?"
        args: list[Any] = [len(prefix), prefix]
        if user_id is not None:
            where += " AND user_id=?"
            args.append(user_id)
        if self._write(f"UPDATE deliveries SET next_at=?, attempts=0 WHERE {where}", self.clock(), *args):
            if self.on_put is not None:
                self.on_put()

    def release_group(self, user_id: str, block_key: str) -> None:
        """One of the group went through: the others are no longer blocked."""
        if block_key.startswith(TIMED):
            return
        if self._write("UPDATE deliveries SET state='pending', block_key=NULL, attempts=0, next_at=? "
                       "WHERE state='blocked' AND user_id=? AND block_key=?", self.clock(), user_id, block_key):
            if self.on_put is not None:
                self.on_put()

    def deliveries(self, user_id: str | None = None) -> list[dict[str, Any]]:
        where = " WHERE user_id=?" if user_id else ""
        return self._read(f"SELECT * FROM deliveries{where} ORDER BY event_id, workflow_id",
                          *((user_id,) if user_id else ()))

    # upkeep ------------------------------------------------------------------------
    def clear_user(self, user_id: str) -> None:
        for table in ("events", "crons", "webhooks"):  # deliveries cascade with events
            self._write(f"DELETE FROM {table} WHERE user_id=?", user_id)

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
