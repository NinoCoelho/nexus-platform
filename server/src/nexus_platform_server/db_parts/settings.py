# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Global admin settings (JSON blobs)."""

from __future__ import annotations

import json
from typing import Any

from ._base import StoreBase, now_iso as _now_iso


class SettingsMixin(StoreBase):
    def get_global_setting(self, key: str) -> dict[str, Any] | None:
        """Global admin config (JSON object) or None if never saved."""
        row = self._conn.execute(
            "SELECT value_json FROM global_settings WHERE key = ?", (key,)
        ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            return None
        return data if isinstance(data, dict) else None

    def set_global_setting(self, key: str, value: dict[str, Any]) -> None:
        with self.write_lock:
            self._conn.execute(
                "INSERT INTO global_settings(key, value_json, updated_at) VALUES(?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,"
                " updated_at=excluded.updated_at",
                (key, json.dumps(value, ensure_ascii=False), _now_iso()),
            )
            self._conn.commit()

    def delete_global_setting(self, key: str) -> None:
        with self.write_lock:
            self._conn.execute("DELETE FROM global_settings WHERE key = ?", (key,))
            self._conn.commit()
