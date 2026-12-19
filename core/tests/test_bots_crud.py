# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""CRUD pela superfície /bots — criar/editar bot direto da UI do chat.

BUG que motivou o teste: POST/PATCH /bots não existiam (só /projects tinha
CRUD) — a UI chamava esses paths no worker, levava 404/405, e cor/ícone/
persona nunca persistiam ("a cor do bot não reflete na lista").
"""

import asyncio
import sqlite3
from pathlib import Path

import pytest
from fastapi import HTTPException

from nexus.home import set_user_home
from nexus.server.routes import bots as bots_routes
from nexus.server.session_store.schema import _PROJECTS_SCHEMA


@pytest.fixture()
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """DB do store e vault root no tmp — NUNCA o ~/.nexus-platform real.

    O ProjectStore não cria schema (a tabela nasce na migração do boot via
    init_fts); o teste aplica o mesmo DDL oficial direto."""
    set_user_home(tmp_path)
    db_path = tmp_path / "sessions.sqlite"
    monkeypatch.setattr(bots_routes, "_DB_PATH", db_path)
    conn = sqlite3.connect(db_path)
    conn.executescript(_PROJECTS_SCHEMA)
    # colunas que as migrações de boot acrescentam (_ensure_bot_columns) e o
    # INSERT do store espera: model + main_session_id
    for col in ("model", "main_session_id"):
        conn.execute(f"ALTER TABLE projects ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    # store.list() conta sessões visíveis por bot (subquery precisa da tabela)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sessions ("
        " id TEXT PRIMARY KEY, project_id TEXT,"
        " hidden INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0)"
    )
    conn.commit()
    conn.close()
    yield tmp_path
    set_user_home(None)


def test_create_bot_persists_color_and_returns_get_shape(isolated_home: Path) -> None:
    created = asyncio.run(
        bots_routes.create_bot(
            {"name": "Analista", "color": "#b45309", "icon": "Brain", "persona": "analisa coisas"}
        )
    )
    assert created["kind"] == "bot"
    assert created["name"] == "Analista"
    assert created["color"] == "#b45309"
    assert created["icon"] == "Brain"
    assert created["handle"]  # slug derivado do nome (invariante do store)

    # a mesma linha volta na listagem do store — é o que pinta a sidebar
    store = bots_routes.ProjectStore(bots_routes._DB_PATH)
    summaries = store.list(limit=10)
    assert [s.color for s in summaries] == ["#b45309"]


def test_create_bot_requires_name(isolated_home) -> None:
    with pytest.raises(HTTPException) as exc:
        asyncio.run(bots_routes.create_bot({"color": "#000"}))
    assert exc.value.status_code == 422


def test_update_bot_changes_color_and_persona(isolated_home) -> None:
    created = asyncio.run(bots_routes.create_bot({"name": "Bot", "color": ""}))
    asyncio.run(
        bots_routes.update_bot(created["id"], {"color": "#0f766e", "persona": "revisada"})
    )
    project = bots_routes.ProjectStore(bots_routes._DB_PATH).get(created["id"])
    assert project is not None
    assert project.color == "#0f766e"
    assert project.persona == "revisada"


def test_update_bot_unknown_id_404(isolated_home) -> None:
    with pytest.raises(HTTPException) as exc:
        asyncio.run(bots_routes.update_bot("nao-existe", {"color": "#000"}))
    assert exc.value.status_code == 404


def test_update_bot_ignores_unknown_fields(isolated_home) -> None:
    """Whitelist do store vale — nada de escrever coluna estranha."""
    created = asyncio.run(bots_routes.create_bot({"name": "Bot"}))
    asyncio.run(bots_routes.update_bot(created["id"], {"vault_path": "/etc", "mode": "x"}))
    project = bots_routes.ProjectStore(bots_routes._DB_PATH).get(created["id"])
    assert project is not None
    assert project.vault_path != "/etc"
