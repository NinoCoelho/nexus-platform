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

    def inbox_list(
        self, user_id: str, *, unread_only: bool = False, limit: int = 50,
        before_id: int | None = None, kinds: list[str] | None = None, q: str = "",
    ) -> list[dict[str, Any]]:
        """Newest first. ``before_id`` is the cursor for the next (older) page."""
        sql = ("SELECT i.*, u.email AS actor_email FROM inbox i"
               " LEFT JOIN users u ON u.id=i.actor_id WHERE i.user_id=?")
        args: list[Any] = [user_id]
        if unread_only:
            sql += " AND i.read_at IS NULL"
        if before_id is not None:
            sql += " AND i.id<?"
            args.append(int(before_id))
        if kinds:
            sql += f" AND i.kind IN ({','.join('?' * len(kinds))})"
            args.extend(kinds)
        if q.strip():
            like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += " AND (i.title LIKE ? ESCAPE '\\' OR i.body LIKE ? ESCAPE '\\' OR u.email LIKE ? ESCAPE '\\')"
            args.extend([like, like, like])
        sql += " ORDER BY i.id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 200)))
        with self.write_lock:
            rows = self._conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["ref"] = json.loads(d.pop("ref_json") or "{}")
            d["actor_email"] = d["actor_email"] or ""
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

    def inbox_mark_unread(self, user_id: str, ids: list[int]) -> int:
        if not ids:
            return 0
        with self.write_lock:
            cur = self._conn.execute(
                f"UPDATE inbox SET read_at=NULL WHERE user_id=? AND id IN ({','.join('?' * len(ids))})",
                (user_id, *[int(i) for i in ids]),
            )
            self._conn.commit()
            return cur.rowcount

    def inbox_get(self, user_id: str, nid: int) -> dict[str, Any] | None:
        with self.write_lock:
            row = self._conn.execute("SELECT * FROM inbox WHERE user_id=? AND id=?", (user_id, nid)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["ref"] = json.loads(item.pop("ref_json") or "{}")
        return item

    def inbox_find_dedupe(self, user_id: str, dedupe_key: str) -> int | None:
        """A notice already raised under this key, read or not: it is never raised twice."""
        with self.write_lock:
            row = self._conn.execute(
                "SELECT id FROM inbox WHERE user_id=? AND json_extract(ref_json, '$.dedupe_key')=? LIMIT 1",
                (user_id, dedupe_key),
            ).fetchone()
        return int(row["id"]) if row else None

    def inbox_unread_ids(
        self, user_id: str, *, session_id: str = "", dedupe_key: str = "", prefix: str = "",
        keep: list[str] | None = None,
    ) -> list[int]:
        """Unread rows about a chat, or raised under a key (or key prefix, minus ``keep``)."""
        sql = "SELECT id, json_extract(ref_json, '$.dedupe_key') AS k FROM inbox WHERE user_id=? AND read_at IS NULL"
        args: list[Any] = [user_id]
        if session_id:
            sql += " AND json_extract(ref_json, '$.session_id')=?"
            args.append(session_id)
        if dedupe_key:
            sql += " AND json_extract(ref_json, '$.dedupe_key')=?"
            args.append(dedupe_key)
        with self.write_lock:
            rows = self._conn.execute(sql, args).fetchall()
        kept = set(keep or [])
        return [int(r["id"]) for r in rows
                if not prefix or (str(r["k"] or "").startswith(prefix) and r["k"] not in kept)]

    def inbox_request_recipients(self, request_id: str) -> list[tuple[str, int]]:
        """``(user_id, inbox id)`` of the unread notices about one access request."""
        with self.write_lock:
            rows = self._conn.execute(
                "SELECT user_id, id FROM inbox WHERE kind='shared_access_request' AND read_at IS NULL"
                " AND json_extract(ref_json, '$.request_id')=?",
                (request_id,),
            ).fetchall()
        return [(str(r["user_id"]), int(r["id"])) for r in rows]
