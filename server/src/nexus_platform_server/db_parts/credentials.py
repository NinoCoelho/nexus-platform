# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Site/service credentials and admin-defined connections."""

from __future__ import annotations

from typing import Any

from ._base import StoreBase, now_iso as _now_iso


class CredentialsMixin(StoreBase):
    # --- site credentials (user scope; secret encrypted at rest) ------
    def upsert_site_credential(
        self, cred_id: str, user_id: str, domain: str, username: str, password_enc: str
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO site_credentials(id, user_id, domain, username, "
                "password_enc, updated_at)"
                " VALUES(?,?,?,?,?,?)"
                " ON CONFLICT(user_id, domain) DO UPDATE SET"
                " username=excluded.username, password_enc=excluded.password_enc,"
                " updated_at=excluded.updated_at",
                (cred_id, user_id, domain, username, password_enc, _now_iso()),
            )
            self._conn.commit()

    def get_site_credential(self, user_id: str, domain: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM site_credentials WHERE user_id = ? AND domain = ?",
            (user_id, domain),
        ).fetchone()
        return dict(row) if row else None

    def list_site_credentials(self, user_id: str) -> list[dict[str, Any]]:
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT id, user_id, domain, username, updated_at FROM site_credentials"
                " WHERE user_id = ? ORDER BY domain",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- service credentials (§7.1) — valores write-only -------------------

    def upsert_credential(
        self, cred_id: str, scope: str, owner_id: str, name: str,
        value_enc: str, kind: str,
    ) -> str:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO credentials(id, scope, owner_id, name, value_enc,"
                " kind, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)"
                " ON CONFLICT(scope, owner_id, name) DO UPDATE SET"
                " value_enc=excluded.value_enc, kind=excluded.kind,"
                " updated_at=excluded.updated_at",
                (cred_id, scope, owner_id, name, value_enc, kind, _now_iso(), _now_iso()),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT id FROM credentials WHERE scope=? AND owner_id=? AND name=?",
                (scope, owner_id, name),
            ).fetchone()
        return str(row["id"])

    def list_credentials(self, scope: str, owner_id: str) -> list[dict[str, Any]]:
        """Metadata only — the value NEVER leaves the control plane (§7.1)."""
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT id, scope, owner_id, name, kind, created_at, updated_at"
                " FROM credentials WHERE scope=? AND owner_id=? ORDER BY name",
                (scope, owner_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_credential(self, cred_id: str) -> dict[str, Any] | None:
        with self.write_lock:
            row = self._conn.execute(
                "SELECT id, scope, owner_id, name, value_enc, kind FROM credentials"
                " WHERE id=?",
                (cred_id,),
            ).fetchone()
        return dict(row) if row else None

    def delete_credential(self, cred_id: str) -> None:
        with self.write_lock:
            self._conn.execute(
                "DELETE FROM credential_grants WHERE credential_id=?", (cred_id,)
            )
            self._conn.execute("DELETE FROM credentials WHERE id=?", (cred_id,))
            self._conn.commit()

    def set_credential_grants(
        self, cred_id: str, grants: list[dict[str, str]]
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "DELETE FROM credential_grants WHERE credential_id=?", (cred_id,)
            )
            for g in grants:
                self._conn.execute(
                    "INSERT INTO credential_grants(credential_id, subject_type,"
                    " subject_id, created_at) VALUES(?,?,?,?)",
                    (cred_id, g["subject_type"], g["subject_id"], _now_iso()),
                )
            self._conn.commit()

    def list_credential_grants(self, cred_id: str) -> list[dict[str, Any]]:
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT subject_type, subject_id FROM credential_grants"
                " WHERE credential_id=? ORDER BY subject_type, subject_id",
                (cred_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- admin-defined connections (MCP servers / REST APIs) -------------------
    def upsert_connection(
        self, conn_id: str, name: str, type_: str, config_json: str,
        secrets_enc: str, enabled: bool,
    ) -> str:
        """Create/replace by ``name``. Returns the (existing or new) id."""
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO connections(id, name, type, config_json, secrets_enc,"
                " enabled, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET type=excluded.type,"
                " config_json=excluded.config_json, secrets_enc=excluded.secrets_enc,"
                " enabled=excluded.enabled, updated_at=excluded.updated_at",
                (conn_id, name, type_, config_json, secrets_enc, int(enabled),
                 _now_iso(), _now_iso()),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT id FROM connections WHERE name=?", (name,)
            ).fetchone()
        return str(row["id"])

    def get_connection(self, conn_id: str) -> dict[str, Any] | None:
        with self.write_lock:
            row = self._conn.execute(
                "SELECT * FROM connections WHERE id=?", (conn_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_connections(self) -> list[dict[str, Any]]:
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT * FROM connections ORDER BY name"
            ).fetchall()
        return [dict(r) for r in rows]

    def set_connection_enabled(self, conn_id: str, enabled: bool) -> None:
        with self.write_lock:
            self._conn.execute(
                "UPDATE connections SET enabled=?, updated_at=? WHERE id=?",
                (int(enabled), _now_iso(), conn_id),
            )
            self._conn.commit()

    def delete_connection(self, conn_id: str) -> None:
        with self.write_lock:
            self._conn.execute("DELETE FROM connection_access WHERE connection_id=?", (conn_id,))
            self._conn.execute("DELETE FROM connections WHERE id=?", (conn_id,))
            self._conn.commit()

    def set_connection_access(self, conn_id: str, groups: list[str]) -> None:
        """``groups`` are plan ids; ``'*'`` = every group."""
        with self.write_lock:
            self._conn.execute("DELETE FROM connection_access WHERE connection_id=?", (conn_id,))
            for g in sorted(set(groups)):
                self._conn.execute(
                    "INSERT INTO connection_access(connection_id, group_id) VALUES(?,?)",
                    (conn_id, g),
                )
            self._conn.commit()

    def list_connection_access(self, conn_id: str) -> list[str]:
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT group_id FROM connection_access WHERE connection_id=? ORDER BY group_id",
                (conn_id,),
            ).fetchall()
        return [str(r["group_id"]) for r in rows]

    def resolve_connections_for_user(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        """Enabled connections the user's group may use (``'*'`` = all groups)."""
        plan_id = str(user.get("plan_id") or "")
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT * FROM connections WHERE enabled=1 AND id IN ("
                " SELECT connection_id FROM connection_access"
                "  WHERE group_id='*' OR group_id=?) ORDER BY name",
                (plan_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def resolve_credentials_for_user(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        """Entitled set of a user (§7.1): own private ones ∪ org
        concedidas a ele (direto/plano) ∪ org concedidas a skills (catalog,
        grupo ou compartilhadas por referência)."""
        uid = str(user["id"])
        plan_id = str(user.get("plan_id") or "")
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT id, scope, owner_id, name, value_enc, kind, updated_at"
                " FROM credentials"
                " WHERE (scope='user' AND owner_id=?)"
                "   OR (scope='org' AND (id IN ("
                "       SELECT credential_id FROM credential_grants"
                "        WHERE (subject_type='user' AND subject_id=?)"
                "           OR (subject_type='plan' AND subject_id=?)"
                "           OR (subject_type='skill' AND subject_id IN ("
                "               SELECT skill FROM skill_grants WHERE user_id=?"
                "               UNION SELECT skill FROM org_skill_access"
                "                WHERE group_id='*' OR group_id=?"
                # skills delivered by sharing (shared_skills_for_user's rule)
                "               UNION SELECT s.name FROM shared_skills s"
                "                WHERE s.owner_user_id<>? AND EXISTS ("
                "                 SELECT 1 FROM shared_skill_grants g WHERE g.skill_id=s.id AND ("
                "                  (g.subject_type='user' AND g.subject_id=?) OR"
                "                  (g.subject_type='group' AND g.subject_id=?)"
                "                  OR g.subject_type='*')))))))"
                # org first, user last: the user's OWN credential
                # wins over the corporate one of the same name when injected into the env.
                " ORDER BY CASE scope WHEN 'org' THEN 0 ELSE 1 END",
                (uid, uid, plan_id, uid, plan_id, uid, uid, plan_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def grant_skill(self, user_id: str, skill: str) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO skill_grants(user_id, skill, granted_at)"
                " VALUES(?,?,?)",
                (user_id, skill, _now_iso()),
            )
            self._conn.commit()

    def revoke_skill(self, user_id: str, skill: str) -> None:
        with self.write_lock:
            self._conn.execute(
                "DELETE FROM skill_grants WHERE user_id = ? AND skill = ?",
                (user_id, skill),
            )
            self._conn.commit()

    def granted_skills(self, user_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT skill FROM skill_grants WHERE user_id = ?", (user_id,)
        ).fetchall()
        return [str(r["skill"]) for r in rows]
