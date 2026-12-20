# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Terminal/socket audit and satellite pending local ops."""

from __future__ import annotations

from typing import Any

from ._base import StoreBase, now_iso as _now_iso


class SatelliteOpsMixin(StoreBase):
    # --- pending_local_op (satellite pending ops) -------------------------
    def insert_terminal_audit(
        self,
        *,
        user_id: str,
        op_id: str,
        command: str,
        cwd: str,
        exit_code: int | None,
        status: str,
        duration_ms: int,
        out_bytes: int,
        container: str,
        destination: str = "server",
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO terminal_audit(ts, user_id, op_id, destination, command,"
                " cwd, exit_code, status, duration_ms, out_bytes, container)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    _now_iso(), user_id, op_id, destination, command[:4000], cwd,
                    exit_code, status, duration_ms, out_bytes, container,
                ),
            )
            self._conn.commit()

    def list_terminal_audit(self, limit: int = 100, user_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM terminal_audit"
        params: list = []
        if user_id:
            sql += " WHERE user_id = ?"
            params.append(user_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def insert_socket_audit(
        self, *, user_id: str, op_id: str, host: str, port: int, protocol: str,
        ip: str, status: str, duration_ms: int, bytes_out: int, bytes_in: int,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO socket_audit(ts, user_id, op_id, host, port, protocol, ip,"
                " status, duration_ms, bytes_out, bytes_in) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (_now_iso(), user_id, op_id, host[:255], port, protocol, ip, status,
                 duration_ms, bytes_out, bytes_in),
            )
            self._conn.commit()

    def list_socket_audit(self, limit: int = 100, user_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM socket_audit"
        params: list = []
        if user_id:
            sql += " WHERE user_id = ?"
            params.append(user_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def insert_pending_op(
        self,
        op_id: str,
        user_id: str,
        device_id: str,
        call_json: str,
        tool: str,
        mutable: bool,
        parked_at: str,
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO pending_ops(op_id, user_id, device_id, call, tool,"
                " mutable, parked_at, status, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    op_id,
                    user_id,
                    device_id,
                    call_json,
                    tool,
                    int(mutable),
                    parked_at,
                    "queued",
                    _now_iso(),
                ),
            )
            self._conn.commit()

    def expire_old_pending(self, cutoff_iso: str) -> int:
        """Park > TTL ⇒ expired (never executes silently — pending-ops.md)."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE pending_ops SET status = 'expired', updated_at = ?"
                " WHERE status IN ('queued','delivered') AND parked_at < ?",
                (_now_iso(), cutoff_iso),
            )
            self._conn.commit()
            return cur.rowcount

    def queued_pending_ops(self, device_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM pending_ops WHERE device_id = ? AND status = 'queued'"
            " ORDER BY parked_at",
            (device_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def queued_pending_ops_for_user(self, user_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM pending_ops WHERE user_id = ? AND status = 'queued'"
            " ORDER BY parked_at",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def queued_pending_ops_for_device(self, user_id: str, device_id: str) -> list[dict[str, Any]]:
        """Queued ops addressed to this device + those with no target (legacy, device_id='')."""
        rows = self._conn.execute(
            "SELECT * FROM pending_ops WHERE user_id = ? AND status = 'queued'"
            " AND (device_id = ? OR device_id = '') ORDER BY parked_at",
            (user_id, device_id),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_pending_op_by_call_id(self, call_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM pending_ops WHERE call LIKE ? AND status IN ('queued','delivered')",
            (f'%"{call_id}"%',),
        ).fetchone()
        return dict(row) if row else None

    def get_pending_op(self, op_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM pending_ops WHERE op_id = ?", (op_id,)
        ).fetchone()
        return dict(row) if row else None

    def set_pending_op_status(
        self, op_id: str, status: str, result: str | None = None
    ) -> None:
        with self.write_lock:
            self._conn.execute(
                "UPDATE pending_ops SET status = ?, result = COALESCE(?, result),"
                " updated_at = ? WHERE op_id = ?",
                (status, result, _now_iso(), op_id),
            )
            self._conn.commit()
