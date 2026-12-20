# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Devices, pairing codes and the multi-satellite device profile."""

from __future__ import annotations

import json
from typing import Any

from ._base import StoreBase, now_iso as _now_iso
from ._base import dt_now_minus_days as _dt_now_minus_days


class DevicesMixin(StoreBase):
    # --- devices -----------------------------------------------------------
    def create_device(
        self,
        device_id: str,
        user_id: str,
        name: str,
        kind: str,
        token_hash: str,
        expires_at: str | None = None,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO devices(device_id, user_id, name, kind, token_hash, "
                "created_at, expires_at) VALUES(?,?,?,?,?,?,?)",
                (device_id, user_id, name, kind, token_hash, _now_iso(), expires_at),
            )
            self._conn.commit()

    def get_active_device_by_token_hash(
        self,
        token_hash: str,
        *,
        kinds: tuple[str, ...] | None = None,
        exclude_kinds: tuple[str, ...] = (),
    ) -> dict[str, Any] | None:
        # §14.1 onboarding: the pairing token has a window (expires_at) — outside
        # it the device does not authenticate; after the first hello the window is cleared.
        # ``kinds`` restricts the accepted type; ``exclude_kinds`` rejects kinds that
        # are NOT general-API credentials (the extension token only works on /ext).
        row = self._conn.execute(
            "SELECT * FROM devices WHERE token_hash = ? AND revoked_at IS NULL "
            "AND (expires_at IS NULL OR expires_at > ?) "
            "AND (access_expires_at IS NULL OR access_expires_at > ?)",
            (token_hash, _now_iso(), _now_iso()),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        if kinds is not None and d.get("kind") not in kinds:
            return None
        if d.get("kind") in exclude_kinds:
            return None
        return d

    # --- pairing codes (Chrome extension) -----------------------------------
    def create_pairing_code(
        self,
        code_hash: str,
        user_id: str,
        kind: str,
        expires_at: str,
        *,
        alias: str | None = None,
        tags: list[str] | None = None,
        make_default: bool = False,
        invite_id: str | None = None,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO pairing_codes(code_hash, user_id, kind, created_at, expires_at,"
                " alias, tags_json, make_default, invite_id) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    code_hash, user_id, kind, _now_iso(), expires_at,
                    alias or None, json.dumps(tags or []), int(make_default), invite_id,
                ),
            )
            self._conn.commit()

    def get_pairing_invite(self, invite_id: str) -> dict[str, Any] | None:
        """Invite status for the UI (who generated it): never exposes the code itself."""
        row = self._conn.execute(
            "SELECT invite_id, user_id, kind, created_at, expires_at, used_at,"
            " consumed_device, alias FROM pairing_codes WHERE invite_id = ?",
            (invite_id,),
        ).fetchone()
        return dict(row) if row else None

    def set_pairing_consumed_device(self, code_hash: str, device_id: str) -> None:
        """Marks WHICH device consumed the invite (after the code→token exchange)."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE pairing_codes SET consumed_device = ? WHERE code_hash = ?",
                (device_id, code_hash),
            )
            self._conn.commit()

    def count_active_pairing_codes(self, user_id: str, kind: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM pairing_codes WHERE user_id = ? AND kind = ? "
            "AND used_at IS NULL AND expires_at > ?",
            (user_id, kind, _now_iso()),
        ).fetchone()
        return int(row["n"])

    def consume_pairing_code(self, code_hash: str, kind: str) -> dict[str, Any] | None:
        """Single-use and atomic: returns the row only if it was free and within its deadline."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE pairing_codes SET used_at = ? WHERE code_hash = ? AND kind = ? "
                "AND used_at IS NULL AND expires_at > ?",
                (_now_iso(), code_hash, kind, _now_iso()),
            )
            self._conn.commit()
            if cur.rowcount != 1:
                return None
        row = self._conn.execute(
            "SELECT * FROM pairing_codes WHERE code_hash = ?", (code_hash,)
        ).fetchone()
        return dict(row) if row else None

    def prune_pairing_codes(self) -> None:
        with self.write_lock:
            self._conn.execute(
                "DELETE FROM pairing_codes WHERE expires_at < ?",
                ((_dt_now_minus_days(1)),),
            )
            self._conn.commit()

    def list_devices_of_kind(self, user_id: str, kind: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT device_id, name, kind, created_at, last_seen, client_version, alias,"
            " tags_json, is_default, os, hostname, capabilities_json, allowed_roots_json,"
            " sensors_json, read_only, unattended, profile, refresh_expires_at"
            " FROM devices "
            "WHERE user_id = ? AND kind = ? AND revoked_at IS NULL ORDER BY created_at DESC",
            (user_id, kind),
        ).fetchall()
        return [dict(r) for r in rows]

    def set_device_session(
        self,
        device_id: str,
        *,
        access_hash: str,
        access_expires_at: str,
        refresh_hash: str,
        refresh_expires_at: str,
    ) -> None:
        """Initial issuance (pairing) of short access + rotating refresh."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE devices SET token_hash = ?, access_expires_at = ?, refresh_hash = ?, "
                "refresh_expires_at = ?, prev_refresh_hash = NULL, refresh_rotated_at = ? "
                "WHERE device_id = ?",
                (access_hash, access_expires_at, refresh_hash, refresh_expires_at, _now_iso(), device_id),
            )
            self._conn.commit()

    def rotate_device_refresh(
        self,
        device_id: str,
        presented_hash: str,
        *,
        access_hash: str,
        access_expires_at: str,
        refresh_hash: str,
        refresh_expires_at: str,
        grace_s: int,
    ) -> dict[str, Any] | None:
        """Atomic refresh exchange. Returns the device row if rotated, else ``None``.

        - current refresh valid → rotates (the previous one stays in ``prev`` for ``grace_s``);
        - the PREVIOUS one within the grace window → rotates again (the earlier response was
          lost on the network; without this a network hiccup would revoke an honest device);
        - the previous one OUTSIDE the window = reuse (stolen token or clone) → revokes the device;
        - any other value/expired/revoked → ``None`` with no effect.
        """
        import datetime as _dt
        import hmac

        with self.write_lock:
            row = self._conn.execute(
                "SELECT * FROM devices WHERE device_id = ? AND revoked_at IS NULL AND kind = 'satellite'",
                (device_id,),
            ).fetchone()
            if not row or not row["refresh_hash"]:
                return None
            d = dict(row)
            now = _now_iso()
            cur = str(d["refresh_hash"])
            prev = str(d.get("prev_refresh_hash") or "")
            if hmac.compare_digest(cur, presented_hash):
                if str(d.get("refresh_expires_at") or "") <= now:
                    return None
                old = cur
            elif prev and hmac.compare_digest(prev, presented_hash):
                rotated = str(d.get("refresh_rotated_at") or "")
                try:
                    age = (_dt.datetime.now(_dt.UTC) - _dt.datetime.fromisoformat(rotated)).total_seconds()
                except ValueError:
                    age = grace_s + 1
                if age > grace_s:
                    self._conn.execute(
                        "UPDATE devices SET revoked_at = ? WHERE device_id = ?", (now, device_id)
                    )
                    self._conn.commit()
                    d["_reuse"] = True
                    return d
                old = cur
            else:
                return None
            self._conn.execute(
                "UPDATE devices SET token_hash = ?, access_expires_at = ?, refresh_hash = ?, "
                "refresh_expires_at = ?, prev_refresh_hash = ?, refresh_rotated_at = ? "
                "WHERE device_id = ?",
                (access_hash, access_expires_at, refresh_hash, refresh_expires_at, old, now, device_id),
            )
            self._conn.commit()
            return d

    def mark_device_paired(self, device_id: str) -> None:
        """First successful hello: consumes the pairing window.

        The token becomes the satellite's reconnection credential (no expiry).
        """
        with self.write_lock:
            self._conn.execute(
                "UPDATE devices SET expires_at = NULL, last_seen = ? WHERE device_id = ?",
                (_now_iso(), device_id),
            )
            self._conn.commit()

    def touch_device(self, device_id: str, client_version: str | None = None) -> None:
        """Records the device's last connection (connected/disconnected).

        ``client_version`` (Chrome extension) is only overwritten when provided."""
        with self.write_lock:
            if client_version:
                self._conn.execute(
                    "UPDATE devices SET last_seen = ?, client_version = ? WHERE device_id = ?",
                    (_now_iso(), client_version, device_id),
                )
            else:
                self._conn.execute(
                    "UPDATE devices SET last_seen = ? WHERE device_id = ?", (_now_iso(), device_id)
                )
            self._conn.commit()

    def list_devices(self, user_id: str | None = None) -> list[dict[str, Any]]:
        if user_id:
            rows = self._conn.execute(
                "SELECT device_id, user_id, name, kind, last_seen, revoked_at"
                " FROM devices WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT device_id, user_id, name, kind, last_seen, revoked_at FROM devices"
            ).fetchall()
        return [dict(r) for r in rows]

    # --- multi-satellite: device profile ----------------------------------
    @staticmethod
    def slugify_alias(text: str) -> str:
        import re

        slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:32]
        return slug or "satellite"

    def alias_in_use(self, user_id: str, alias: str) -> bool:
        slug = self.slugify_alias(alias)
        return bool(
            self._conn.execute(
                "SELECT 1 FROM devices WHERE user_id = ? AND alias = ? AND revoked_at IS NULL",
                (user_id, slug),
            ).fetchone()
        )

    def assign_alias(self, user_id: str, device_id: str, base: str) -> str:
        """Gives the device an alias unique per user (``base``, ``base-2``…).

        Idempotent: if the device already has an alias, returns it unchanged."""
        with self.write_lock:
            cur = self._conn.execute(
                "SELECT alias FROM devices WHERE device_id = ? AND user_id = ?",
                (device_id, user_id),
            ).fetchone()
            if cur is None:
                return ""
            if cur["alias"]:
                return str(cur["alias"])
            taken = {
                str(r["alias"])
                for r in self._conn.execute(
                    "SELECT alias FROM devices WHERE user_id = ? AND alias IS NOT NULL",
                    (user_id,),
                ).fetchall()
            }
            root = self.slugify_alias(base)
            alias, n = root, 2
            while alias in taken or alias == "server":  # 'server' = gateway sandbox
                alias = f"{root}-{n}"
                n += 1
            self._conn.execute(
                "UPDATE devices SET alias = ? WHERE device_id = ?", (alias, device_id)
            )
            self._conn.commit()
            return alias

    def get_device(self, user_id: str, device_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM devices WHERE device_id = ? AND user_id = ? AND revoked_at IS NULL",
            (device_id, user_id),
        ).fetchone()
        return dict(row) if row else None

    def update_device_hello(
        self,
        device_id: str,
        *,
        os_name: str | None,
        hostname: str | None,
        capabilities: list[str],
        allowed_roots: list[str],
        read_only: bool = False,
        unattended: bool = False,
        profile: str | None = None,
    ) -> None:
        """Persists what the satellite declares in ``hello`` (does not touch alias/tags/default)."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE devices SET os = ?, hostname = ?, capabilities_json = ?,"
                " allowed_roots_json = ?, read_only = ?, unattended = ?, profile = ? WHERE device_id = ?",
                (
                    os_name,
                    hostname,
                    json.dumps(capabilities, ensure_ascii=False),
                    json.dumps(allowed_roots, ensure_ascii=False),
                    int(read_only),
                    int(unattended),
                    profile,
                    device_id,
                ),
            )
            self._conn.commit()

    def update_device_sensors(self, device_id: str, sensors: list[dict[str, str]]) -> None:
        """List of local sensors the satellite announces (hello or ``sensors`` frame)."""
        with self.write_lock:
            self._conn.execute(
                "UPDATE devices SET sensors_json = ? WHERE device_id = ?",
                (json.dumps(sensors, ensure_ascii=False), device_id),
            )
            self._conn.commit()

    def update_device_profile(
        self,
        user_id: str,
        device_id: str,
        *,
        alias: str | None = None,
        tags: list[str] | None = None,
        is_default: bool | None = None,
    ) -> str | None:
        """User edit. Returns None if ok, or the error code
        (``not_found`` | ``alias_taken`` | ``alias_reserved``)."""
        with self.write_lock:
            row = self._conn.execute(
                "SELECT device_id FROM devices WHERE device_id = ? AND user_id = ?"
                " AND revoked_at IS NULL",
                (device_id, user_id),
            ).fetchone()
            if row is None:
                return "not_found"
            if alias is not None:
                slug = self.slugify_alias(alias)
                if slug == "server":
                    return "alias_reserved"
                clash = self._conn.execute(
                    "SELECT 1 FROM devices WHERE user_id = ? AND alias = ? AND device_id != ?",
                    (user_id, slug, device_id),
                ).fetchone()
                if clash:
                    return "alias_taken"
                self._conn.execute(
                    "UPDATE devices SET alias = ? WHERE device_id = ?", (slug, device_id)
                )
            if tags is not None:
                clean = sorted({self.slugify_alias(t) for t in tags if str(t).strip()})[:12]
                self._conn.execute(
                    "UPDATE devices SET tags_json = ? WHERE device_id = ?",
                    (json.dumps(clean), device_id),
                )
            if is_default is True:
                self._conn.execute(
                    "UPDATE devices SET is_default = 0 WHERE user_id = ?", (user_id,)
                )
                self._conn.execute(
                    "UPDATE devices SET is_default = 1 WHERE device_id = ?", (device_id,)
                )
            elif is_default is False:
                self._conn.execute(
                    "UPDATE devices SET is_default = 0 WHERE device_id = ?", (device_id,)
                )
            self._conn.commit()
            return None

    def revoke_device(self, device_id: str) -> bool:
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE devices SET revoked_at = ? WHERE device_id = ? AND revoked_at IS NULL",
                (_now_iso(), device_id),
            )
            self._conn.commit()
            return cur.rowcount > 0
