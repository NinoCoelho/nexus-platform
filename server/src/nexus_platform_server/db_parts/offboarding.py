# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Offboarding/handover audit + grants and user account deletion."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from ._base import StoreBase, now_iso as _now_iso


class OffboardingMixin(StoreBase):
    # --- offboarding / handover ------------------------------------------------
    # No FKs on purpose: audit rows and (revoked) grants must survive the deletion
    # of the user row they mention (ids and emails are copied into the rows).
    def insert_offboard_audit(
        self, *, actor: str, target_user: str, action: str, recipient: str = "",
        reason: str = "", detail: dict[str, Any] | None = None, op_id: str = "",
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO offboard_audit(ts, actor, target_user, recipient, action,"
                " reason, detail_json, op_id) VALUES(?,?,?,?,?,?,?,?)",
                (
                    _now_iso(), actor, target_user, recipient, action, reason[:2000],
                    json.dumps(detail or {}, ensure_ascii=False, default=str), op_id,
                ),
            )
            self._conn.commit()

    def list_offboard_audit(
        self, limit: int = 100, user_id: str | None = None, actions: list[str] | None = None,
        before_id: int | None = None, offset: int = 0,
    ) -> list[dict]:
        where: list[str] = []
        params: list = []
        if user_id:
            where.append("(target_user = ? OR recipient = ?)")
            params += [user_id, user_id]
        if actions:
            where.append(f"action IN ({','.join('?' * len(actions))})")
            params += actions
        if before_id is not None:
            where.append("id < ?")
            params.append(int(before_id))
        sql = "SELECT * FROM offboard_audit"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params += [max(1, min(int(limit), 500)), max(0, int(offset))]
        return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def create_handover_grant(
        self, grant_id: str, source_user_id: str, recipient_user_id: str,
        granted_by: str, reason: str, include_history: bool,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO handover_grants(id, source_user_id, recipient_user_id,"
                " granted_by, reason, include_history, created_at) VALUES(?,?,?,?,?,?,?)",
                (grant_id, source_user_id, recipient_user_id, granted_by, reason,
                 1 if include_history else 0, _now_iso()),
            )
            self._conn.commit()

    def get_handover_grant(self, grant_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM handover_grants WHERE id = ?", (grant_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_handover_grants(
        self, *, source_user_id: str | None = None, recipient_user_id: str | None = None,
        active_only: bool = False,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM handover_grants WHERE 1=1"
        params: list = []
        if source_user_id:
            sql += " AND source_user_id = ?"
            params.append(source_user_id)
        if recipient_user_id:
            sql += " AND recipient_user_id = ?"
            params.append(recipient_user_id)
        if active_only:
            sql += " AND revoked_at IS NULL"
        sql += " ORDER BY created_at, id"
        return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def revoke_handover_grant(self, grant_id: str) -> bool:
        """True when an active grant was revoked now (idempotent: already revoked = False)."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE handover_grants SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (_now_iso(), grant_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def unpublish_owner_dashboards(self, owner_user_id: str) -> list[str]:
        """Unpublishes every published dashboard of the owner; returns their slugs.
        The slug stays reserved (same rule as a manual unpublish)."""
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT slug FROM published_dashboards WHERE owner_user_id = ? AND published = 1",
                (owner_user_id,),
            ).fetchall()
            self._conn.execute(
                "UPDATE published_dashboards SET published = 0, version = version + 1"
                " WHERE owner_user_id = ? AND published = 1",
                (owner_user_id,),
            )
            self._conn.commit()
            return [str(r["slug"]) for r in rows]

    # tables keyed by the user: (table, column). Usage/routing/terminal/socket audit rows
    # are deliberately KEPT (cost history; they only carry the opaque id).
    _USER_OWNED = (
        ("auth_sessions", "user_id"), ("devices", "user_id"), ("pairing_codes", "user_id"),
        ("password_resets", "user_id"), ("quota_state", "user_id"), ("quota_resets", "user_id"),
        ("pending_ops", "user_id"), ("desktop_approvals", "user_id"),
        ("site_credentials", "user_id"), ("skill_grants", "user_id"),
        ("skill_overrides", "user_id"), ("skill_clones", "user_id"),
        ("session_routing_state", "user_id"), ("push_devices", "user_id"), ("push_watches", "user_id"),
        ("user_identity", "user_id"), ("oidc_handoff", "user_id"), ("kb_proposals", "user_id"),
        ("m365_tokens", "user_id"), ("m365_states", "user_id"),
        ("m365_wants", "user_id"), ("m365_poll", "user_id"),
        ("google_accounts", "user_id"), ("google_states", "user_id"),
        ("google_wants", "user_id"), ("google_poll", "user_id"),
        ("published_dashboards", "owner_user_id"),
        ("handover_grants", "source_user_id"), ("handover_grants", "recipient_user_id"),
    )

    def delete_user_account(self, user_id: str) -> None:
        """Removes the user row and everything keyed by it (NOT the offboard_audit)."""
        with self.write_lock:
            for table, col in self._USER_OWNED:
                try:
                    self._conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (user_id,))
                except sqlite3.OperationalError:
                    continue  # optional table (enterprise/push) not created in this DB
            self._conn.execute(
                "DELETE FROM credentials WHERE scope = 'user' AND owner_id = ?", (user_id,)
            )
            self._conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            self._conn.commit()
