# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Cross-user inbox: notifications one user's action raises for another (access
requests and decisions today; assignments next)."""

from __future__ import annotations

import json
from typing import Any

from ._base import StoreBase, now_iso as _now_iso


class InboxMixin(StoreBase):
    def inbox_add(
        self, user_id: str, kind: str, title: str, body: str = "",
        ref: dict[str, Any] | None = None, actor_id: str = "",
    ) -> int:
        with self.write_lock:
            cur = self._conn.execute(
                "INSERT INTO inbox(user_id, kind, title, body, ref_json, actor_id, created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (user_id, kind, title[:200], body[:2000],
                 json.dumps(ref or {}, ensure_ascii=False, default=str), actor_id, _now_iso()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def inbox_list(self, user_id: str, *, unread_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT * FROM inbox WHERE user_id=?"
        if unread_only:
            sql += " AND read_at IS NULL"
        sql += " ORDER BY id DESC LIMIT ?"
        with self.write_lock:
            rows = self._conn.execute(sql, (user_id, max(1, min(int(limit), 200)))).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["ref"] = json.loads(d.pop("ref_json") or "{}")
            out.append(d)
        return out

    def inbox_unread_count(self, user_id: str) -> int:
        with self.write_lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM inbox WHERE user_id=? AND read_at IS NULL", (user_id,),
            ).fetchone()
        return int(row["n"])

    def inbox_mark_read(self, user_id: str, ids: list[int] | None = None) -> int:
        """Marks ``ids`` (or every unread when None) read; only the user's own rows."""
        with self.write_lock:
            if ids is None:
                cur = self._conn.execute(
                    "UPDATE inbox SET read_at=? WHERE user_id=? AND read_at IS NULL", (_now_iso(), user_id),
                )
            else:
                if not ids:
                    return 0
                marks = ",".join("?" * len(ids))
                cur = self._conn.execute(
                    f"UPDATE inbox SET read_at=? WHERE user_id=? AND read_at IS NULL AND id IN ({marks})",
                    (_now_iso(), user_id, *[int(i) for i in ids]),
                )
            self._conn.commit()
            return cur.rowcount

    def inbox_mark_request_read(self, request_id: str) -> int:
        """A decided access request is no longer news to any of the managers who were asked."""
        with self.write_lock:
            cur = self._conn.execute(
                "UPDATE inbox SET read_at=? WHERE kind='shared_access_request' AND read_at IS NULL"
                " AND json_extract(ref_json, '$.request_id')=?",
                (_now_iso(), request_id),
            )
            self._conn.commit()
            return cur.rowcount
