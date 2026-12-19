# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Human approvals for dashboard exposure, kept OUTSIDE the vault.

The definition (``dashboards/<id>.yaml``) lives in the vault, which the agent can
write with ``vault_write``. So the YAML alone can never be trusted to say "this is
public": the decision a human made is stored here, in a SQLite file in the worker
home (``dashboards.db``), unreachable by vault tools.

Rules:
* effective access = min(YAML mode, approved mode); no record = ``private``.
* ``public`` additionally requires the sources of the YAML to match the approved ones
  (fingerprint equal, or only removals: every current source was already approved);
  otherwise the new snapshot is held back (last approved stays up).
* Only actor ``"ui"`` may approve ``public``; the agent is capped at ``restricted``.

Migration: dashboards that existed before this store have no record, hence are
effectively ``private`` until a human approves them (feature not launched yet).
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..sqlite_base import SqliteStore
from .model import Dashboard

ACCESS_ORDER = {"private": 0, "restricted": 1, "public": 2}
REASON_SOURCES = "fontes alteradas"
REASON_ELEVATED = "acesso elevado fora da tela"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    dashboard_id        TEXT PRIMARY KEY,
    approved_mode       TEXT NOT NULL,
    sources_fingerprint TEXT NOT NULL,
    approved_at         TEXT NOT NULL,
    sources_json        TEXT NOT NULL DEFAULT '[]'
);
"""


def min_mode(a: str, b: str) -> str:
    return a if ACCESS_ORDER.get(a, 0) <= ACCESS_ORDER.get(b, 0) else b


def _source_items(d: Dashboard) -> list[str]:
    return sorted(
        json.dumps([w.type, w.source], sort_keys=True, ensure_ascii=False, default=str)
        for w in d.widgets
        if w.source
    )


def sources_fingerprint(d: Dashboard) -> str:
    """Stable hash of every widget's (type, source); order of widgets is irrelevant."""
    return hashlib.sha256(json.dumps(_source_items(d)).encode()).hexdigest()


class ApprovalStore(SqliteStore):
    _SCHEMA = _SCHEMA

    def __init__(self, db_path: Path | str = ":memory:") -> None:
        super().__init__(Path(db_path))

    def get(self, did: str) -> dict[str, str] | None:
        row = self._db.execute("SELECT * FROM approvals WHERE dashboard_id=?", (did,)).fetchone()
        return dict(row) if row else None

    def set(self, did: str, d: Dashboard, mode: str | None = None) -> None:
        self._db.execute(
            "INSERT INTO approvals (dashboard_id, approved_mode, sources_fingerprint, approved_at, sources_json) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(dashboard_id) DO UPDATE SET "
            "approved_mode=excluded.approved_mode, sources_fingerprint=excluded.sources_fingerprint, "
            "approved_at=excluded.approved_at, sources_json=excluded.sources_json",
            (did, mode or d.access.mode, sources_fingerprint(d),
             datetime.now(UTC).isoformat(timespec="seconds"), json.dumps(_source_items(d))),
        )
        self._db.commit()

    def delete(self, did: str) -> None:
        self._db.execute("DELETE FROM approvals WHERE dashboard_id=?", (did,))
        self._db.commit()


def _sources_ok(d: Dashboard, rec: dict[str, str]) -> bool:
    if rec["sources_fingerprint"] == sources_fingerprint(d):
        return True
    return set(_source_items(d)) <= set(json.loads(rec.get("sources_json") or "[]"))


def evaluate(d: Dashboard, rec: dict[str, str] | None) -> tuple[str, dict[str, Any] | None]:
    """(effective mode, pending_approval | None) for the dashboard as currently in the YAML."""
    approved = rec["approved_mode"] if rec else "private"
    eff = min_mode(d.access.mode, approved)
    if ACCESS_ORDER[d.access.mode] > ACCESS_ORDER.get(approved, 0):
        return eff, {"reason": REASON_ELEVATED, "requested_mode": d.access.mode}
    if eff == "public" and (rec is None or not _sources_ok(d, rec)):
        return eff, {"reason": REASON_SOURCES, "requested_mode": "public"}
    return eff, None


def is_held(eff: str, pending: dict[str, Any] | None) -> bool:
    """True when a new public snapshot must NOT be sent (sources changed)."""
    return eff == "public" and pending is not None
