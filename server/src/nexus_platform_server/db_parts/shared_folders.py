# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared folders: gateway-owned vault folders granted to users, groups or everyone."""

from __future__ import annotations

import json
from typing import Any

from ._base import StoreBase, now_iso as _now_iso

ROLE_RANK = {"reader": 1, "editor": 2, "manager": 3}
SUBJECT_TYPES = ("user", "group", "*")


def best_role(*roles: str | None) -> str | None:
    ranked = [r for r in roles if r in ROLE_RANK]
    return max(ranked, key=ROLE_RANK.__getitem__) if ranked else None


class SharedFoldersMixin(StoreBase):
    def create_shared_folder(self, folder_id: str, name: str, owner_user_id: str) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO shared_folders(id, name, owner_user_id, created_at) VALUES(?,?,?,?)",
                (folder_id, name, owner_user_id, _now_iso()),
            )
            self._conn.commit()

    def get_shared_folder(self, folder_id: str) -> dict[str, Any] | None:
        with self.write_lock:
            row = self._conn.execute("SELECT * FROM shared_folders WHERE id=?", (folder_id,)).fetchone()
        return dict(row) if row else None

    def list_shared_folders(self) -> list[dict[str, Any]]:
        with self.write_lock:
            rows = self._conn.execute("SELECT * FROM shared_folders ORDER BY name").fetchall()
        return [dict(r) for r in rows]

    def delete_shared_folder(self, folder_id: str) -> None:
        with self.write_lock:
            self._conn.execute("DELETE FROM shared_folder_grants WHERE folder_id=?", (folder_id,))
            self._conn.execute("DELETE FROM shared_folders WHERE id=?", (folder_id,))
            self._conn.commit()

    def put_shared_grant(
        self, folder_id: str, subject_type: str, subject_id: str, role: str, granted_by: str,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO shared_folder_grants(folder_id, subject_type, subject_id, role,"
                " granted_by, created_at) VALUES(?,?,?,?,?,?)"
                " ON CONFLICT(folder_id, subject_type, subject_id) DO UPDATE SET"
                " role=excluded.role, granted_by=excluded.granted_by",
                (folder_id, subject_type, subject_id, role, granted_by, _now_iso()),
            )
            self._conn.commit()

    def delete_shared_grant(self, folder_id: str, subject_type: str, subject_id: str) -> bool:
        with self.write_lock:
            cur = self._conn.execute(
                "DELETE FROM shared_folder_grants WHERE folder_id=? AND subject_type=? AND subject_id=?",
                (folder_id, subject_type, subject_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_shared_grants(self, folder_id: str) -> list[dict[str, Any]]:
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT * FROM shared_folder_grants WHERE folder_id=? ORDER BY subject_type, subject_id",
                (folder_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def shared_role_for_user(self, folder: dict[str, Any], user: dict[str, Any]) -> str | None:
        """Effective role: owner = manager; else the best of user / group (plan) / ``*`` grants."""
        if str(folder["owner_user_id"]) == str(user["id"]):
            return "manager"
        plan_id = str(user.get("plan_id") or "")
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT role FROM shared_folder_grants WHERE folder_id=? AND ("
                " (subject_type='user' AND subject_id=?) OR"
                " (subject_type='group' AND subject_id=?) OR subject_type='*')",
                (folder["id"], str(user["id"]), plan_id),
            ).fetchall()
        return best_role(*(r["role"] for r in rows))

    def shared_folders_for_user(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        """Folders the user can see, each with the effective ``role``."""
        out: list[dict[str, Any]] = []
        for folder in self.list_shared_folders():
            role = self.shared_role_for_user(folder, user)
            if role:
                out.append({**folder, "role": role})
        return out

    def insert_shared_audit(
        self, *, actor: str, folder_id: str, action: str, detail: dict[str, Any] | None = None,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO shared_folder_audit(ts, actor, folder_id, action, detail_json)"
                " VALUES(?,?,?,?,?)",
                (_now_iso(), actor, folder_id, action,
                 json.dumps(detail or {}, ensure_ascii=False, default=str)),
            )
            self._conn.commit()

    def list_shared_audit(self, folder_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT * FROM shared_folder_audit WHERE folder_id=? ORDER BY id DESC LIMIT ?",
                (folder_id, max(1, min(int(limit), 500))),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- access requests ---------------------------------------------------------
    def find_shared_folder_by_name(self, name: str) -> dict[str, Any] | None:
        with self.write_lock:
            row = self._conn.execute("SELECT * FROM shared_folders WHERE name=?", (name,)).fetchone()
        return dict(row) if row else None

    def create_access_request(self, req_id: str, folder_id: str, requester_id: str, role: str, note: str) -> bool:
        """False when the requester already has a pending request for this folder."""
        with self.write_lock:
            dup = self._conn.execute(
                "SELECT 1 FROM shared_access_requests WHERE folder_id=? AND requester_id=? AND status='pending'",
                (folder_id, requester_id),
            ).fetchone()
            if dup:
                return False
            self._conn.execute(
                "INSERT INTO shared_access_requests(id, folder_id, requester_id, role, note, created_at)"
                " VALUES(?,?,?,?,?,?)",
                (req_id, folder_id, requester_id, role, note[:500], _now_iso()),
            )
            self._conn.commit()
            return True

    def count_pending_requests(self, requester_id: str) -> int:
        with self.write_lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM shared_access_requests WHERE requester_id=? AND status='pending'",
                (requester_id,),
            ).fetchone()
        return int(row["n"])

    def get_access_request(self, req_id: str) -> dict[str, Any] | None:
        with self.write_lock:
            row = self._conn.execute("SELECT * FROM shared_access_requests WHERE id=?", (req_id,)).fetchone()
        return dict(row) if row else None

    def list_access_requests(self, *, folder_ids: list[str] | None = None, requester_id: str | None = None,
                             status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        where, params = [], []
        if folder_ids is not None:
            if not folder_ids:
                return []
            where.append(f"folder_id IN ({','.join('?' * len(folder_ids))})")
            params += folder_ids
        if requester_id:
            where.append("requester_id=?")
            params.append(requester_id)
        if status:
            where.append("status=?")
            params.append(status)
        sql = "SELECT * FROM shared_access_requests"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        with self.write_lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def decide_access_request(self, req_id: str, status: str, decided_by: str, decided_role: str = "") -> bool:
        """Only a pending request can be decided (single decision, no flip-flop)."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE shared_access_requests SET status=?, decided_by=?, decided_role=?, decided_at=?"
                " WHERE id=? AND status='pending'",
                (status, decided_by, decided_role, _now_iso(), req_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    MAX_MANAGER_RECIPIENTS = 20

    def folder_managers(self, folder: dict[str, Any]) -> list[str]:
        """Owner, direct manager grants and the active members of manager groups (capped).

        A ``*`` manager grant is not expanded (it would page the whole company); the owner
        and explicit managers always come first so the cap never drops them.
        """
        ids = {str(folder["owner_user_id"])}
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT subject_type, subject_id FROM shared_folder_grants WHERE folder_id=?"
                " AND role='manager' AND subject_type IN ('user','group')", (folder["id"],),
            ).fetchall()
        groups = {str(r["subject_id"]) for r in rows if r["subject_type"] == "group"}
        ids.update(str(r["subject_id"]) for r in rows if r["subject_type"] == "user")
        out = sorted(ids)
        if groups:
            members = sorted(
                str(u["id"]) for u in self.list_users()
                if u.get("plan_id") in groups and u.get("status") in (None, "active") and str(u["id"]) not in ids
            )
            out += members[: max(0, self.MAX_MANAGER_RECIPIENTS - len(out))]
        return out
