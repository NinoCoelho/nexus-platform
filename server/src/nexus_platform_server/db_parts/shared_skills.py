# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skills shared at the source: owner + grants (user / group / everyone)."""

from __future__ import annotations

from typing import Any

from ._base import StoreBase, now_iso as _now_iso


class SharedSkillsMixin(StoreBase):
    def create_shared_skill(self, skill_id: str, owner_user_id: str, name: str) -> bool:
        with self.write_lock:
            if self._conn.execute("SELECT 1 FROM shared_skills WHERE owner_user_id=? AND name=?",
                                  (owner_user_id, name)).fetchone():
                return False
            self._conn.execute(
                "INSERT INTO shared_skills(id, owner_user_id, name, created_at) VALUES(?,?,?,?)",
                (skill_id, owner_user_id, name, _now_iso()))
            self._conn.commit()
            return True

    def get_shared_skill(self, skill_id: str) -> dict[str, Any] | None:
        with self.write_lock:
            row = self._conn.execute("SELECT * FROM shared_skills WHERE id=?", (skill_id,)).fetchone()
        return dict(row) if row else None

    def list_shared_skills(self, owner_user_id: str | None = None) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM shared_skills", []
        if owner_user_id:
            sql += " WHERE owner_user_id=?"
            params.append(owner_user_id)
        with self.write_lock:
            rows = self._conn.execute(sql + " ORDER BY created_at, name", params).fetchall()
        return [dict(r) for r in rows]

    def delete_shared_skill(self, skill_id: str) -> None:
        with self.write_lock:
            self._conn.execute("DELETE FROM shared_skill_grants WHERE skill_id=?", (skill_id,))
            self._conn.execute("DELETE FROM shared_skills WHERE id=?", (skill_id,))
            self._conn.commit()

    def put_shared_skill_grant(self, skill_id: str, subject_type: str, subject_id: str, granted_by: str) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO shared_skill_grants(skill_id, subject_type, subject_id, granted_by,"
                " created_at) VALUES(?,?,?,?,?)", (skill_id, subject_type, subject_id, granted_by, _now_iso()))
            self._conn.commit()

    def delete_shared_skill_grant(self, skill_id: str, subject_type: str, subject_id: str) -> bool:
        with self.write_lock:
            cur = self._conn.execute(
                "DELETE FROM shared_skill_grants WHERE skill_id=? AND subject_type=? AND subject_id=?",
                (skill_id, subject_type, subject_id))
            self._conn.commit()
            return cur.rowcount > 0

    def list_shared_skill_grants(self, skill_id: str) -> list[dict[str, Any]]:
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT * FROM shared_skill_grants WHERE skill_id=? ORDER BY subject_type, subject_id",
                (skill_id,)).fetchall()
        return [dict(r) for r in rows]

    def shared_skills_for_user(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        """Skills other users shared with this user (never their own), oldest share first."""
        plan_id = str(user.get("plan_id") or "")
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT s.* FROM shared_skills s WHERE s.owner_user_id<>? AND EXISTS ("
                " SELECT 1 FROM shared_skill_grants g WHERE g.skill_id=s.id AND ("
                "  (g.subject_type='user' AND g.subject_id=?) OR"
                "  (g.subject_type='group' AND g.subject_id=?) OR g.subject_type='*'))"
                " ORDER BY s.created_at, s.name", (str(user["id"]), str(user["id"]), plan_id)).fetchall()
        return [dict(r) for r in rows]
