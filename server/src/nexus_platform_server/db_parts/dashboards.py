# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Published dashboards (permanent slug)."""

from __future__ import annotations

import json
from typing import Any

from ._base import StoreBase


class DashboardsMixin(StoreBase):
    # --- published dashboards (permanent slug: unpublishing does not free it) -----
    def get_published_dashboard(self, slug: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM published_dashboards WHERE slug = ?", (slug,)
        ).fetchone()
        return dict(row) if row else None

    def published_dashboard_owners(self) -> set[str]:
        """Owners with at least one published dashboard (published=1) — cheap query."""
        rows = self._conn.execute(
            "SELECT DISTINCT owner_user_id FROM published_dashboards WHERE published = 1"
        ).fetchall()
        return {str(r["owner_user_id"]) for r in rows}

    def upsert_published_dashboard(
        self,
        slug: str,
        owner_user_id: str,
        *,
        title: str,
        access: str,
        group_ids: list[str],
        user_ids: list[str],
        snapshot: dict[str, Any],
        branding: dict[str, Any] | None,
        updated_at: str,
    ) -> int | None:
        """Creates/updates and returns the new ``version``; None if the slug belongs to another owner."""
        with self.write_lock:
            row = self._conn.execute(
                "SELECT owner_user_id, version FROM published_dashboards WHERE slug = ?",
                (slug,),
            ).fetchone()
            if row and str(row["owner_user_id"]) != owner_user_id:
                return None
            version = int(row["version"]) + 1 if row else 1
            self._conn.execute(
                "INSERT INTO published_dashboards(slug, owner_user_id, title, access,"
                " group_ids_json, user_ids_json, snapshot_json, branding_json, version,"
                " updated_at, published) VALUES(?,?,?,?,?,?,?,?,?,?,1)"
                " ON CONFLICT(slug) DO UPDATE SET title=excluded.title,"
                " access=excluded.access, group_ids_json=excluded.group_ids_json,"
                " user_ids_json=excluded.user_ids_json, snapshot_json=excluded.snapshot_json,"
                " branding_json=excluded.branding_json, version=excluded.version,"
                " updated_at=excluded.updated_at, published=1",
                (
                    slug, owner_user_id, title, access,
                    json.dumps(group_ids), json.dumps(user_ids),
                    json.dumps(snapshot, ensure_ascii=False),
                    json.dumps(branding, ensure_ascii=False) if branding else None,
                    version, updated_at,
                ),
            )
            self._conn.commit()
            return version

    def unpublish_dashboard(self, slug: str, owner_user_id: str) -> bool | None:
        """True = unpublished; False = slug nonexistent; None = belongs to another owner."""
        with self.write_lock:
            row = self._conn.execute(
                "SELECT owner_user_id FROM published_dashboards WHERE slug = ?", (slug,)
            ).fetchone()
            if not row:
                return False
            if str(row["owner_user_id"]) != owner_user_id:
                return None
            self._conn.execute(
                "UPDATE published_dashboards SET published = 0, version = version + 1"
                " WHERE slug = ?",
                (slug,),
            )
            self._conn.commit()
            return True
