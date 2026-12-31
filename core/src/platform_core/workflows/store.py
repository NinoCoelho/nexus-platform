# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Run state for workflows: SQLite, append-only stage ledger.

Definitions live in the vault (source of truth). This store only holds
*execution* state, so it is safe to rebuild/discard without losing workflows.
The latest event per stage is the stage's status, so a run can always be
reconstructed after a restart.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ..sqlite_base import SqliteStore

PENDING, RUNNING, COMPLETED, SKIPPED, FAILED, PAUSED, ROLLED_BACK = (
    "PENDING", "RUNNING", "COMPLETED", "SKIPPED", "FAILED", "PAUSED", "ROLLED_BACK",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS workflow_runs (
    id            TEXT PRIMARY KEY,
    workflow_id   TEXT NOT NULL,
    def_hash      TEXT NOT NULL,
    status        TEXT NOT NULL,
    trigger_json  TEXT NOT NULL DEFAULT '{}',
    owner         TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wfruns_wf ON workflow_runs(workflow_id, created_at);
CREATE TABLE IF NOT EXISTS workflow_stage_events (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id     TEXT NOT NULL,
    stage_id   TEXT NOT NULL,
    status     TEXT NOT NULL,
    attempt    INTEGER NOT NULL DEFAULT 1,
    output_json TEXT,
    error      TEXT,
    ts         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wfev_run ON workflow_stage_events(run_id, seq);
CREATE TABLE IF NOT EXISTS workflow_outbox (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    depth       INTEGER NOT NULL DEFAULT 0,
    origin_wf   TEXT,
    status      TEXT NOT NULL DEFAULT 'NEW',
    note        TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wfoutbox_status ON workflow_outbox(status, seq);
CREATE TABLE IF NOT EXISTS workflow_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_state (
    workflow_id  TEXT PRIMARY KEY,
    enabled      INTEGER NOT NULL DEFAULT 0,
    webhook_token TEXT,
    last_cron_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_wfstate_token ON workflow_state(webhook_token) WHERE webhook_token IS NOT NULL;
"""


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class WorkflowStore(SqliteStore):
    _SCHEMA = _SCHEMA

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self._path = db_path
        # Phase 5: idempotency key for events pushed from outside (satellite hooks).
        cols = {r[1] for r in self._db.execute("PRAGMA table_info(workflow_outbox)").fetchall()}
        if "dedupe_key" not in cols:
            self._db.execute("ALTER TABLE workflow_outbox ADD COLUMN dedupe_key TEXT")
        self._db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_wfoutbox_dedupe ON workflow_outbox(dedupe_key) "
            "WHERE dedupe_key IS NOT NULL"
        )
        # A rate-limited event stays queued: ``fired_json`` lists the workflows it already started.
        for col in ("not_before", "fired_json"):
            if col not in cols:
                self._db.execute(f"ALTER TABLE workflow_outbox ADD COLUMN {col} TEXT")
        # Event-queue deliveries: one run per delivery, however often the gateway sends it.
        if "delivery_id" not in {r[1] for r in self._db.execute("PRAGMA table_info(workflow_runs)").fetchall()}:
            self._db.execute("ALTER TABLE workflow_runs ADD COLUMN delivery_id TEXT")
        self._db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_wfruns_delivery ON workflow_runs(delivery_id) "
            "WHERE delivery_id IS NOT NULL"
        )
        if "auto_approve" not in {r[1] for r in self._db.execute("PRAGMA table_info(workflow_state)").fetchall()}:
            self._db.execute("ALTER TABLE workflow_state ADD COLUMN auto_approve INTEGER NOT NULL DEFAULT 0")
        self._db.commit()

    def create_run(
        self, workflow_id: str, def_hash: str, trigger: dict[str, Any], owner: str | None = None,
        delivery_id: str | None = None,
    ) -> str:
        rid = uuid.uuid4().hex
        now = _now()
        self._db.execute(
            "INSERT INTO workflow_runs (id, workflow_id, def_hash, status, trigger_json, owner, created_at, "
            "updated_at, delivery_id) VALUES (?, ?, ?, 'PENDING', ?, ?, ?, ?, ?)",
            (rid, workflow_id, def_hash, json.dumps(trigger, ensure_ascii=False), owner, now, now, delivery_id),
        )
        self._db.commit()
        return rid

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM workflow_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["trigger"] = json.loads(d.pop("trigger_json"))
        return d

    def run_by_delivery(self, delivery_id: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT id FROM workflow_runs WHERE delivery_id=?", (delivery_id,)).fetchone()
        return self.get_run(row["id"]) if row else None

    def forget_delivery(self, delivery_id: str) -> None:
        self._db.execute("UPDATE workflow_runs SET delivery_id=NULL WHERE delivery_id=?", (delivery_id,))
        self._db.commit()

    def set_run_status(self, run_id: str, status: str) -> None:
        self._db.execute(
            "UPDATE workflow_runs SET status=?, updated_at=? WHERE id=?", (status, _now(), run_id)
        )
        self._db.commit()

    def run_ids_with_status(self, status: str) -> list[str]:
        return [r[0] for r in self._db.execute("SELECT id FROM workflow_runs WHERE status=?", (status,))]

    def list_runs(self, workflow_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT id, workflow_id, status, owner, created_at, updated_at FROM workflow_runs"
        args: tuple = ()
        if workflow_id:
            sql += " WHERE workflow_id=?"
            args = (workflow_id,)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        return [dict(r) for r in self._db.execute(sql, (*args, limit)).fetchall()]

    def add_event(
        self,
        run_id: str,
        stage_id: str,
        status: str,
        *,
        attempt: int = 1,
        output: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        self._db.execute(
            "INSERT INTO workflow_stage_events (run_id, stage_id, status, attempt, output_json, error, ts) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                run_id, stage_id, status, attempt,
                json.dumps(output, ensure_ascii=False) if output is not None else None,
                error, _now(),
            ),
        )
        self._db.commit()

    def events(self, run_id: str) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT seq, stage_id, status, attempt, output_json, error, ts "
            "FROM workflow_stage_events WHERE run_id=? ORDER BY seq",
            (run_id,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["output"] = json.loads(d.pop("output_json")) if d["output_json"] is not None else None
            out.append(d)
        return out

    def stage_states(self, run_id: str) -> dict[str, dict[str, Any]]:
        """Latest event per stage (the stage's effective state)."""
        states: dict[str, dict[str, Any]] = {}
        for ev in self.events(run_id):
            states[ev["stage_id"]] = ev
        return states

    def outputs(self, run_id: str) -> dict[str, Any]:
        """Outputs of COMPLETED stages, keyed by stage id."""
        return {
            sid: ev["output"] or {}
            for sid, ev in self.stage_states(run_id).items()
            if ev["status"] == COMPLETED
        }

    # -- operational state (activation is runtime state, not part of the YAML) --

    def get_state(self, workflow_id: str) -> dict[str, Any]:
        row = self._db.execute(
            "SELECT enabled, webhook_token, last_cron_at, auto_approve FROM workflow_state WHERE workflow_id=?",
            (workflow_id,),
        ).fetchone()
        if not row:
            return {"enabled": False, "webhook_token": None, "last_cron_at": None, "auto_approve": False}
        return {"enabled": bool(row[0]), "webhook_token": row[1], "last_cron_at": row[2], "auto_approve": bool(row[3])}

    def _upsert_state(self, workflow_id: str, **cols: Any) -> None:
        with self._db.lock:
            self._upsert_state_locked(workflow_id, cols)

    def _upsert_state_locked(self, workflow_id: str, cols: dict[str, Any]) -> None:
        self._db.execute("INSERT OR IGNORE INTO workflow_state (workflow_id) VALUES (?)", (workflow_id,))
        for k, v in cols.items():
            assert k in {"enabled", "webhook_token", "last_cron_at", "auto_approve"}
            self._db.execute(f"UPDATE workflow_state SET {k}=? WHERE workflow_id=?", (v, workflow_id))
        self._db.commit()

    def set_enabled(self, workflow_id: str, enabled: bool) -> None:
        self._upsert_state(workflow_id, enabled=int(enabled))

    def set_auto_approve(self, workflow_id: str, on: bool) -> None:
        self._upsert_state(workflow_id, auto_approve=int(on))

    def set_webhook_token(self, workflow_id: str, token: str | None) -> None:
        self._upsert_state(workflow_id, webhook_token=token)

    def get_meta(self, key: str) -> str | None:
        with closing(self._conn()) as c:
            row = c.execute("SELECT value FROM workflow_meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with closing(self._conn()) as c:
            c.execute("INSERT INTO workflow_meta (key, value) VALUES (?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            c.commit()

    def set_last_cron(self, workflow_id: str, iso: str) -> None:
        self._upsert_state(workflow_id, last_cron_at=iso)

    def find_by_webhook_token(self, token: str) -> str | None:
        row = self._db.execute(
            "SELECT workflow_id FROM workflow_state WHERE webhook_token=? AND enabled=1", (token,)
        ).fetchone()
        return row[0] if row else None

    def delete_state(self, workflow_id: str) -> None:
        self._db.execute("DELETE FROM workflow_state WHERE workflow_id=?", (workflow_id,))
        self._db.commit()

    # -- event outbox ----------------------------------------------------------
    # Producers (kanban/vault hooks) run on arbitrary threads, so each outbox
    # call uses its own short-lived connection (WAL) instead of the shared one.

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(str(self._path), timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def enqueue_event(
        self, kind: str, payload: dict[str, Any], *, depth: int = 0, origin_wf: str | None = None,
        dedupe_key: str | None = None,
    ) -> int:
        """Insert an event; returns its seq, or 0 if ``dedupe_key`` was already queued/seen."""
        with closing(self._conn()) as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO workflow_outbox (kind, payload_json, depth, origin_wf, created_at, dedupe_key) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (kind, json.dumps(payload, ensure_ascii=False, default=str), depth, origin_wf, _now(), dedupe_key),
            )
            c.commit()
            return int(cur.lastrowid or 0) if cur.rowcount else 0

    def pending_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT seq, kind, payload_json, depth, origin_wf, fired_json, created_at FROM workflow_outbox "
                "WHERE status='NEW' AND (not_before IS NULL OR not_before <= ?) ORDER BY seq LIMIT ?",
                (_now(), limit),
            ).fetchall()
        return [
            {"seq": r["seq"], "kind": r["kind"], "payload": json.loads(r["payload_json"]),
             "depth": r["depth"], "origin_wf": r["origin_wf"], "fired": json.loads(r["fired_json"] or "[]"),
             "created_at": r["created_at"]}
            for r in rows
        ]

    def defer_event(self, seq: int, fired: list[str], not_before: str, note: str) -> None:
        with closing(self._conn()) as c:
            c.execute("UPDATE workflow_outbox SET fired_json=?, not_before=?, note=? WHERE seq=?",
                      (json.dumps(fired), not_before, note, seq))
            c.commit()

    def mark_event(self, seq: int, status: str, note: str | None = None) -> None:
        with closing(self._conn()) as c:
            c.execute("UPDATE workflow_outbox SET status=?, note=? WHERE seq=?", (status, note, seq))
            c.commit()

    def prune_outbox(self, keep_days: int = 7) -> int:
        cutoff = (datetime.now(UTC) - timedelta(days=keep_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with closing(self._conn()) as c:
            cur = c.execute("DELETE FROM workflow_outbox WHERE status!='NEW' AND created_at < ?", (cutoff,))
            c.commit()
            return cur.rowcount or 0

    def count_runs_since(self, workflow_id: str, since_iso: str) -> int:
        row = self._db.execute(
            "SELECT COUNT(*) FROM workflow_runs WHERE workflow_id=? AND created_at >= ?",
            (workflow_id, since_iso),
        ).fetchone()
        return int(row[0])
