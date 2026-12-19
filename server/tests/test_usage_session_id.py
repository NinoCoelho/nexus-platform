# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""usage_events.session_id — the LLM proxy records the worker's chat session
(X-Nexus-Session-Id header) and the overview aggregates tokens/preview per session."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

from nexus_platform_server.db import PlatformStore
from nexus_platform_server.llm_proxy import chat_completions
from test_models_router import (  # noqa: F401
    _UPSTREAM_OK,
    _llm_platform,
    _LLMRequest,
    _ScriptedUpstream,
    _upstream_key,
)


class _RecordingQuota:
    """Like the real QuotaEngine: writes usage via store.insert_usage (which
    adopts the ContextVars published by the proxy)."""

    def __init__(self, store: PlatformStore) -> None:
        self._store = store

    def check_and_reserve(self, user_id, plan, est_usd):
        return SimpleNamespace(allowed=True, gate=None, resets_left=0)

    def reconcile(self, user_id, est_usd, actual_usd, *, model, input_tokens, output_tokens, **_):
        self._store.insert_usage(user_id, "llm", model, input_tokens, output_tokens, actual_usd)

    def release(self, user_id, est_usd) -> None:
        pass


async def _call(platform, headers: dict[str, str]) -> None:
    req = _LLMRequest(platform, {"model": "fast", "messages": [{"role": "user", "content": "oi"}]})
    req.headers.update(headers)
    resp = await chat_completions(req)
    assert resp.status_code == 200


async def test_proxy_records_session_id_and_aggregates(tmp_path: Path) -> None:
    upstream = _ScriptedUpstream([{"status": 200, "json": _UPSTREAM_OK}] * 3)
    platform = _llm_platform(tmp_path, models=[{"name": "fast", "default": True}], upstream=upstream)
    platform.quota = _RecordingQuota(platform.store)

    await _call(platform, {"x-nexus-session-id": "sess-A"})
    await _call(platform, {"x-nexus-session-id": "sess-A"})
    await _call(platform, {})  # no header ⇒ no session

    usage = platform.store.session_usage()
    assert set(usage) == {"sess-A"}
    assert usage["sess-A"]["tokens"] == 60  # 2 × (10 + 20)
    assert usage["sess-A"]["calls"] == 2


def test_session_id_column_migrates_on_legacy_db(tmp_path: Path) -> None:
    db = tmp_path / "legacy.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE usage_events(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,"
        " ts TEXT NOT NULL, kind TEXT NOT NULL, model TEXT, input_tokens INTEGER DEFAULT 0,"
        " output_tokens INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0, call_ref TEXT)"
    )
    con.commit()
    con.close()
    for _ in range(2):  # idempotente
        PlatformStore(db)
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(usage_events)")}
    assert "session_id" in cols
