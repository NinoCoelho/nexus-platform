# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skill catalog, per-user/per-group skill state and user->group move."""

from __future__ import annotations

from typing import Any

from ._base import StoreBase, now_iso as _now_iso


class SkillsMixin(StoreBase):
    # --- skill catalog (publish → clone → promote) -------------------

    def effective_org_skills(self, user: dict[str, Any]) -> set[str]:
        """Org skills visible to the user: individual grant ∪ access by
        grupo (`org_skill_access`, '*' = todos)."""
        uid = str(user["id"])
        plan_id = str(user.get("plan_id") or "")
        rows = self._conn.execute(
            "SELECT skill FROM skill_grants WHERE user_id=? "
            "UNION SELECT skill FROM org_skill_access WHERE group_id='*' OR group_id=?",
            (uid, plan_id),
        ).fetchall()
        return {str(r["skill"]) for r in rows}

    def set_org_skill_access(self, skill: str, groups: list[str]) -> None:
        with self.write_lock:
            self._conn.execute("DELETE FROM org_skill_access WHERE skill=?", (skill,))
            for g in sorted(set(groups)):
                self._conn.execute(
                    "INSERT INTO org_skill_access(skill, group_id) VALUES(?, ?)", (skill, g)
                )
            self._conn.commit()

    def org_skill_access(self, skill: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT group_id FROM org_skill_access WHERE skill=? ORDER BY group_id", (skill,)
        ).fetchall()
        return [str(r["group_id"]) for r in rows]

    def catalog_get(self, name: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM skill_catalog WHERE name=?", (name,)).fetchone()
        return dict(row) if row else None

    def catalog_list(self, include_withdrawn: bool = False) -> list[dict[str, Any]]:
        q = "SELECT * FROM skill_catalog"
        if not include_withdrawn:
            q += " WHERE status='published'"
        return [dict(r) for r in self._conn.execute(q + " ORDER BY name").fetchall()]

    def catalog_publish(
        self, name: str, owner_id: str, description: str, sha256: str,
        requires_keys_json: str, scan_report_json: str,
    ) -> int:
        """New immutable version; creates the item on first publication. Returns the version."""
        now = _now_iso()
        with self.write_lock:
            cur = self.catalog_get(name)
            version = (int(cur["latest_version"]) + 1) if cur else 1
            if cur is None:
                self._conn.execute(
                    "INSERT INTO skill_catalog(name, owner_id, description, latest_version,"
                    " created_at, updated_at) VALUES(?,?,?,?,?,?)",
                    (name, owner_id, description, version, now, now),
                )
            else:
                self._conn.execute(
                    "UPDATE skill_catalog SET description=?, latest_version=?, status='published',"
                    " updated_at=? WHERE name=?",
                    (description, version, now, name),
                )
            self._conn.execute(
                "INSERT INTO skill_catalog_versions(name, version, sha256, requires_keys_json,"
                " scan_report_json, published_at) VALUES(?,?,?,?,?,?)",
                (name, version, sha256, requires_keys_json, scan_report_json, now),
            )
            self._conn.commit()
        return version

    def catalog_version(self, name: str, version: int) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM skill_catalog_versions WHERE name=? AND version=?", (name, version)
        ).fetchone()
        return dict(row) if row else None

    def catalog_set(self, name: str, **cols: Any) -> None:
        allowed = {"status", "tier"}
        if not cols or not set(cols) <= allowed:
            raise ValueError(f"catalog_set: invalid columns {sorted(set(cols) - allowed)}")
        sets = ", ".join(f"{k}=?" for k in cols)
        with self.write_lock:
            self._conn.execute(
                f"UPDATE skill_catalog SET {sets}, updated_at=? WHERE name=?",
                (*cols.values(), _now_iso(), name),
            )
            self._conn.commit()

    def record_clone(self, user_id: str, skill: str, origin_name: str, origin_version: int) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO skill_clones(user_id, skill, origin_name, origin_version, cloned_at)"
                " VALUES(?,?,?,?,?) ON CONFLICT(user_id, skill) DO UPDATE SET"
                " origin_name=excluded.origin_name, origin_version=excluded.origin_version,"
                " cloned_at=excluded.cloned_at",
                (user_id, skill, origin_name, origin_version, _now_iso()),
            )
            self._conn.commit()

    def clone_updates(self, user_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT c.skill, c.origin_name, c.origin_version, k.latest_version"
            " FROM skill_clones c JOIN skill_catalog k ON k.name=c.origin_name"
            " WHERE c.user_id=? AND k.status='published' AND k.latest_version>c.origin_version",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def catalog_audit(
        self, actor: str, action: str, name: str, version: int | None = None, detail: str = ""
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO skill_catalog_audit(ts, actor, action, name, version, detail)"
                " VALUES(?,?,?,?,?,?)",
                (_now_iso(), actor, action, name, version, detail),
            )
            self._conn.commit()

    def revoke_skill_everywhere(self, skill: str) -> None:
        """Demote: removes individual grants and group access."""
        with self.write_lock:
            self._conn.execute("DELETE FROM skill_grants WHERE skill=?", (skill,))
            self._conn.execute("DELETE FROM org_skill_access WHERE skill=?", (skill,))
            self._conn.commit()

    # --- §14.1 per-user skill overrides -------------------------------

    def set_skill_override(self, user_id: str, skill: str, enabled: bool) -> None:
        """Explicit user toggle (both on and off persist)."""
        self._conn.execute(
            "INSERT INTO skill_overrides(user_id, skill, enabled, updated_at) "
            "VALUES(?, ?, ?, ?) ON CONFLICT(user_id, skill) "
            "DO UPDATE SET enabled=excluded.enabled, updated_at=excluded.updated_at",
            (user_id, skill, 1 if enabled else 0, _now_iso()),
        )
        self._conn.commit()

    def skill_overrides(self, user_id: str) -> dict[str, bool]:
        """All of the user's explicit toggles (for the UI)."""
        rows = self._conn.execute(
            "SELECT skill, enabled FROM skill_overrides WHERE user_id = ?", (user_id,)
        ).fetchall()
        return {str(r["skill"]): bool(r["enabled"]) for r in rows}

    def disabled_skills(self, user_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT skill FROM skill_overrides WHERE user_id = ? AND enabled = 0",
            (user_id,),
        ).fetchall()
        return [str(r["skill"]) for r in rows]

    # --- groups ("plans") — skills per group; quota is EXCLUSIVELY the
    #     group's (user→group association via set_user_group) ---------------

    def set_group_skill(self, group_id: str, skill: str, enabled: bool) -> None:
        """enabled=1 grants (in addition to the seed); enabled=0 denies (removes from the seed)."""
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO group_skills(group_id, skill, enabled, updated_at) "
                "VALUES(?, ?, ?, ?) ON CONFLICT(group_id, skill) "
                "DO UPDATE SET enabled=excluded.enabled, updated_at=excluded.updated_at",
                (group_id, skill, 1 if enabled else 0, _now_iso()),
            )
            self._conn.commit()

    def get_group_skills(self, group_id: str) -> dict[str, bool]:
        """All of the group's skill toggles (absence = follows the seed/grants)."""
        rows = self._conn.execute(
            "SELECT skill, enabled FROM group_skills WHERE group_id = ?", (group_id,)
        ).fetchall()
        return {str(r["skill"]): bool(r["enabled"]) for r in rows}

    def delete_group_skill(self, group_id: str, skill: str) -> bool:
        """Removes the group row — the base universe applies again (seed ∪ grants)."""
        with self.write_lock:
            cur = self._conn.execute(
                "DELETE FROM group_skills WHERE group_id = ? AND skill = ?",
                (group_id, skill),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def set_user_group(self, user_id: str, group_id: str) -> bool:
        """Associates the user with a group (users.plan_id). False = user or
        grupo inexistente — nada muda (a rota desambigua o 404).

        The NEW group's ceiling applies immediately downward: if the state of the
        current period carries allowance from the old (larger) group, it is
        clamped — accumulated consumption does not migrate. Slack (a more
        generous group) only opens in the next period: allowance is a snapshot of the
        period (same semantics as editing the plan)."""
        with self.write_lock:
            if (
                self._conn.execute(
                    "SELECT 1 FROM users WHERE id = ?", (user_id,)
                ).fetchone() is None
                or self._conn.execute(
                    "SELECT 1 FROM plans WHERE id = ?", (group_id,)
                ).fetchone() is None
            ):
                return False
            self._conn.execute(
                "UPDATE users SET plan_id = ? WHERE id = ?", (group_id, user_id)
            )
            new_quota = self._conn.execute(
                "SELECT quota_monthly_usd FROM plans WHERE id = ?", (group_id,)
            ).fetchone()["quota_monthly_usd"]
            if new_quota is not None:
                # Clamp only the current period (the most recent row —
                # period_key "YYYY-MM" sorts lexicographically). States
                # of earlier periods are dead and are not touched.
                row = self._conn.execute(
                    "SELECT period_key, allowance_usd FROM quota_state"
                    " WHERE user_id = ? ORDER BY period_key DESC LIMIT 1",
                    (user_id,),
                ).fetchone()
                if (
                    row is not None
                    and row["allowance_usd"] is not None
                    and float(row["allowance_usd"]) > float(new_quota)
                ):
                    self._conn.execute(
                        "UPDATE quota_state SET allowance_usd = ?, updated_at = ?"
                        " WHERE user_id = ? AND period_key = ?",
                        (float(new_quota), _now_iso(), user_id, row["period_key"]),
                    )
            self._conn.commit()
            return True
