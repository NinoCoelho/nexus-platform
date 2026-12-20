# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Users, plans (groups), invites, password reset and auth sessions."""

from __future__ import annotations

import hashlib
from typing import Any

from ._base import StoreBase, now_iso as _now_iso

INVITE_HASH_PREFIX = "h1:"  # invites.token holds "h1:<sha256>" for invites issued since the hardening


class AccountsMixin(StoreBase):
    # --- users ---------------------------------------------------------
    def count_users(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
        return int(row["n"])

    def create_user(
        self,
        user_id: str,
        email: str,
        password_hash: str,
        role: str,
        plan_id: str | None,
        home_path: str,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO users(id, email, password_hash, role, status, "
                "plan_id, home_path, created_at)"
                " VALUES(?,?,?,?, 'active', ?, ?, ?)",
                (user_id, email, password_hash, role, plan_id, home_path, _now_iso()),
            )
            self._conn.commit()

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
        return dict(row) if row else None

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def set_user_language(self, user_id: str, language: str | None) -> bool:
        """Stores the UI language (``pt``/``en``/``es``; None = follow the browser)."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE users SET language = ? WHERE id = ?", (language, user_id)
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_users(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM users ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    # --- plans ----------------------------------------------------------
    def create_plan(
        self,
        plan_id: str,
        name: str,
        quota_monthly_usd: float | None,
        gate_weekly_pct: float,
        resets_per_month: int,
        reset_release_pct: float,
        reset_source: str,
        flags_json: str = "{}",
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO plans(id, name, quota_monthly_usd, gate_weekly_pct,"
                " resets_per_month, reset_release_pct, reset_source, flags_json, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    plan_id,
                    name,
                    quota_monthly_usd,
                    gate_weekly_pct,
                    resets_per_month,
                    reset_release_pct,
                    reset_source,
                    flags_json,
                    _now_iso(),
                ),
            )
            self._conn.commit()

    def get_plan(self, plan_id: str | None) -> dict[str, Any] | None:
        if not plan_id:
            return None
        row = self._conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
        return dict(row) if row else None

    def get_plan_by_name(self, name: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM plans WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None

    def list_plans(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM plans ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def default_plan_id(self) -> str:
        """Plano 'default' ilimitado — criado no primeiro uso."""
        row = self.get_plan_by_name("default")
        if row:
            return str(row["id"])
        plan_id = "plan-default"
        self.create_plan(plan_id, "default", None, 25, 0, 20, "pool")
        return plan_id

    def update_plan(
        self,
        plan_id: str,
        *,
        name: str | None = None,
        quota_monthly_usd: float | None = None,
        gate_weekly_pct: float | None = None,
        resets_per_month: int | None = None,
        reset_release_pct: float | None = None,
        reset_source: str | None = None,
        flags_json: str | None = None,
    ) -> dict[str, Any] | None:
        """Partial PATCH — None fields stay as they are. Returns None
        = grupo inexistente."""
        with self.write_lock:
            row = self._conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
            if row is None:
                return None
            merged = dict(row)
            if name is not None:
                merged["name"] = name
            if quota_monthly_usd is not None:
                merged["quota_monthly_usd"] = quota_monthly_usd
            if gate_weekly_pct is not None:
                merged["gate_weekly_pct"] = gate_weekly_pct
            if resets_per_month is not None:
                merged["resets_per_month"] = resets_per_month
            if reset_release_pct is not None:
                merged["reset_release_pct"] = reset_release_pct
            if reset_source is not None:
                merged["reset_source"] = reset_source
            if flags_json is not None:
                merged["flags_json"] = flags_json
            self._conn.execute(
                "UPDATE plans SET name=?, quota_monthly_usd=?, gate_weekly_pct=?,"
                " resets_per_month=?, reset_release_pct=?, reset_source=?, flags_json=?"
                " WHERE id=?",
                (
                    merged["name"],
                    merged["quota_monthly_usd"],
                    merged["gate_weekly_pct"],
                    merged["resets_per_month"],
                    merged["reset_release_pct"],
                    merged["reset_source"],
                    merged["flags_json"],
                    plan_id,
                ),
            )
            self._conn.commit()
            return merged

    # --- invites ---------------------------------------------------------
    def create_invite(
        self, token: str, email: str, plan_id: str | None, expires_at: str, created_by: str
    ) -> None:
        """Stores only the sha256 of the token (the plaintext lives in the link)."""
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO invites(token, email, plan_id, expires_at, created_by, created_at)"
                " VALUES(?,?,?,?,?,?)",
                (INVITE_HASH_PREFIX + hashlib.sha256(token.encode("utf-8")).hexdigest(),
                 email, plan_id, expires_at, created_by, _now_iso()),
            )
            self._conn.commit()

    @staticmethod
    def invite_keys(token: str) -> tuple[str, ...]:
        """Row keys a presented invite token may live under: the hashed form
        (new invites) and, for legacy plaintext rows, the raw token. A value that
        already looks like a stored hash ("h1:") is never accepted as plaintext —
        a leaked DB must not double as valid invite tokens."""
        hashed = INVITE_HASH_PREFIX + hashlib.sha256(token.encode("utf-8")).hexdigest()
        return (hashed,) if ":" in token else (hashed, token)

    def get_invite(self, token: str) -> dict[str, Any] | None:
        for key in self.invite_keys(token):
            row = self._conn.execute("SELECT * FROM invites WHERE token = ?", (key,)).fetchone()
            if row:
                return dict(row)
        return None

    def consume_invite(self, token: str) -> bool:
        """Marks the invite used atomically; False if already used (race)."""
        keys = self.invite_keys(token)
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE invites SET used_at = ? WHERE used_at IS NULL AND token IN ("
                + ",".join("?" * len(keys)) + ")",
                (_now_iso(), *keys),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def release_invite(self, token: str) -> None:
        keys = self.invite_keys(token)
        with self.write_lock:
            self._conn.execute(
                "UPDATE invites SET used_at = NULL WHERE token IN ("
                + ",".join("?" * len(keys)) + ")",
                keys,
            )
            self._conn.commit()

    def mark_invite_used(self, token: str) -> None:
        self.consume_invite(token)

    def list_invites(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM invites ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    # --- password reset ----------------------------------------------------
    def create_password_reset(
        self, token_hash: str, user_id: str, expires_at: str, created_by: str
    ) -> None:
        """One pending reset per user: issuing another invalidates the previous ones."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE password_resets SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (_now_iso(), user_id),
            )
            self._conn.execute(
                "INSERT INTO password_resets(token_hash, user_id, expires_at, created_by,"
                " created_at) VALUES(?,?,?,?,?)",
                (token_hash, user_id, expires_at, created_by, _now_iso()),
            )
            self._conn.commit()

    def get_password_reset(self, token_hash: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM password_resets WHERE token_hash = ?", (token_hash,)
        ).fetchone()
        return dict(row) if row else None

    def consume_password_reset(self, token_hash: str) -> bool:
        """Marks as used atomically; False if already used (race)."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE password_resets SET used_at = ? WHERE token_hash = ? AND used_at IS NULL",
                (_now_iso(), token_hash),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def set_user_password_hash(self, user_id: str, password_hash: str) -> bool:
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id)
            )
            self._conn.commit()
            return cur.rowcount > 0

    # --- auth sessions -----------------------------------------------------
    def create_session(
        self,
        session_id: str,
        user_id: str,
        token_hash: str,
        expires_at: str,
        user_agent: str = "",
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO auth_sessions(id, user_id, token_hash, created_at, "
                "expires_at, user_agent)"
                " VALUES(?,?,?,?,?,?)",
                (session_id, user_id, token_hash, _now_iso(), expires_at, user_agent),
            )
            self._conn.commit()

    def get_active_session(self, session_id: str) -> dict[str, Any] | None:
        """Revoked/expired session ⇒ None — the short JWT validates against this table."""
        row = self._conn.execute(
            "SELECT * FROM auth_sessions WHERE id = ? AND revoked_at IS NULL AND expires_at > ?",
            (session_id, _now_iso()),
        ).fetchone()
        return dict(row) if row else None

    def revoke_session(self, session_id: str) -> bool:
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE auth_sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (_now_iso(), session_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def revoke_all_sessions(self, user_id: str) -> int:
        """Revokes ALL of the user's active sessions (admin action) —
        retorna quantas foram revogadas."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE auth_sessions SET revoked_at = ?"
                " WHERE user_id = ? AND revoked_at IS NULL",
                (_now_iso(), user_id),
            )
            self._conn.commit()
            return cur.rowcount

    def revoke_other_sessions(self, user_id: str, keep_session_id: str | None) -> int:
        """Revokes the user's active sessions, except ``keep_session_id``."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE auth_sessions SET revoked_at = ?"
                " WHERE user_id = ? AND revoked_at IS NULL AND id IS NOT ?",
                (_now_iso(), user_id, keep_session_id),
            )
            self._conn.commit()
            return cur.rowcount

    def list_sessions(self, user_id: str | None = None) -> list[dict[str, Any]]:
        if user_id:
            rows = self._conn.execute(
                "SELECT id, user_id, created_at, expires_at, revoked_at, user_agent"
                " FROM auth_sessions WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT id, user_id, created_at, expires_at, revoked_at, user_agent"
                " FROM auth_sessions ORDER BY created_at DESC LIMIT 500"
            ).fetchall()
        return [dict(r) for r in rows]
