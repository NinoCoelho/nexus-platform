# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Publishable snapshot of a dashboard: layout + resolved widget data.

Contract (consumed by the gateway)::

    {"version": 1, "slug", "title", "updated_at", "branding": None,
     "access": {"mode", "groups", "users"}, "refresh": "off"|"30s"|...,
     "widgets": [{"id", "type", "title", "x", "y", "w", "h", "data", "error"}]}

A widget that fails to resolve has ``data: None`` and an ``error`` string; it
never breaks the snapshot.

``updated_at`` = max(dashboard.updated_at, last time a widget's data *changed*).
Data change is tracked per (dashboard, widget) by content hash: a rebuild that
yields identical data does not move the clock (otherwise a TV polling the
preview would always read "updated now"). The first build after a process
start has no baseline and falls back to ``dashboard.updated_at``.
"""

from __future__ import annotations

import hashlib
import json
import threading
from typing import Any

from . import widgets as widget_registry
from .model import Dashboard, now_iso

SNAPSHOT_VERSION = 1

# (dashboard id, widget id) -> (data hash, ISO time the hash was first seen changing)
_data_state: dict[tuple[str, str], tuple[str, str]] = {}
_lock = threading.Lock()


def _stamp(did: str, wid: str, data: Any, error: str | None, floor: str) -> str:
    digest = hashlib.sha256(
        json.dumps([data, error], sort_keys=True, default=str).encode()
    ).hexdigest()
    key = (did, wid)
    with _lock:
        prev = _data_state.get(key)
        if prev is None:
            _data_state[key] = (digest, floor)
            return floor
        if prev[0] != digest:
            _data_state[key] = (digest, now_iso())
        return _data_state[key][1]


def build_snapshot(dashboard: Dashboard) -> dict[str, Any]:
    widgets: list[dict[str, Any]] = []
    updated = dashboard.updated_at
    for w in dashboard.widgets:
        res = widget_registry.resolve(w.type, w.source, w.config)
        error = None if res.get("ok") else str(res.get("error") or "erro desconhecido")
        data = None if error else {k: v for k, v in res.items() if k != "ok"}
        updated = max(updated, _stamp(dashboard.id, w.id, data, error, dashboard.updated_at))
        title = w.config.get("title")
        widgets.append({
            "id": w.id, "type": w.type, "title": title if isinstance(title, str) and title else w.id,
            "x": w.x, "y": w.y, "w": w.w, "h": w.h, "data": data, "error": error,
        })
    with _lock:  # forget removed widgets
        live = {w.id for w in dashboard.widgets}
        for k in [k for k in _data_state if k[0] == dashboard.id and k[1] not in live]:
            del _data_state[k]
    return {
        "version": SNAPSHOT_VERSION, "slug": dashboard.slug, "title": dashboard.title,
        "updated_at": updated, "branding": None, "access": dashboard.access.to_dict(),
        "refresh": dashboard.refresh, "widgets": widgets,
    }
