# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""POST/PATCH/GET /bots carregam o modelo por bot (platform_core)."""

import asyncio
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from platform_core.server.routes import bots as bots_routes
from platform_core.server.session_store.schema import _PROJECTS_SCHEMA


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "sessions.sqlite"
    monkeypatch.setattr(bots_routes, "_DB_PATH", path)
    conn = sqlite3.connect(path)
    conn.executescript(_PROJECTS_SCHEMA)
    for col in ("model", "main_session_id"):
        conn.execute(f"ALTER TABLE projects ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, project_id TEXT,"
        " hidden INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0)"
    )
    conn.commit()
    conn.close()
    return path


def test_model_roundtrip(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    created = asyncio.run(
        bots_routes.create_bot(bots_routes.BotCreatePayload(name="Pesq", model="strategy:economy"))
    )
    assert created["model"] == "strategy:economy"
    patched = asyncio.run(
        bots_routes.update_bot(created["id"], bots_routes.BotPatchPayload(model="gpt-x"))
    )
    assert patched["model"] == "gpt-x"
    # without model in the patch the value is not erased
    kept = asyncio.run(
        bots_routes.update_bot(created["id"], bots_routes.BotPatchPayload(name="Pesq2"))
    )
    assert kept["model"] == "gpt-x"
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(mutable_state={})))
    store = SimpleNamespace(get=lambda _sid: None)
    monkeypatch.setattr(bots_routes, "get_sessions", lambda _r: store)
    listed = asyncio.run(bots_routes.list_bots(req))  # type: ignore[arg-type]
    assert [b["model"] for b in listed if b["id"] == created["id"]] == ["gpt-x"]
