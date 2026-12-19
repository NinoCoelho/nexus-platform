# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Session-scoped vault paths resolve for the UI as they do for the agent.

The agent's ``vault_write`` puts a new note under ``sessions/{sid}/`` when its
top-level folder doesn't exist yet, and the model tends to cite the short path
(``vault://research/x.md``). The UI's ``/vault/file`` and ``/vault/raw`` take an
optional ``session_id`` so that short link still opens the note.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import HTTPException

import platform_core.vault as vault
from platform_core.agent.context import CURRENT_SESSION_ID
from platform_core.server.routes import vault as vault_routes
from platform_core.tools import vault_tool

SID = "s1abc"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(vault, "_VAULT_ROOT", tmp_path)
    note = tmp_path / "sessions" / SID / "research" / "x.md"
    note.parent.mkdir(parents=True)
    note.write_text("# achado\n", encoding="utf-8")
    return tmp_path


async def test_short_path_resolves_with_session(root: Path) -> None:
    res = await vault_routes.vault_read_file("research/x.md", session_id=SID)
    assert res["path"] == f"sessions/{SID}/research/x.md"
    assert "achado" in res["content"]


async def test_short_path_without_session_is_404(root: Path) -> None:
    with pytest.raises(HTTPException) as exc:
        await vault_routes.vault_read_file("research/x.md")
    assert exc.value.status_code == 404


async def test_plain_file_wins_over_session_copy(root: Path) -> None:
    plain = root / "research" / "x.md"
    plain.parent.mkdir(parents=True)
    plain.write_text("raiz\n", encoding="utf-8")
    res = await vault_routes.vault_read_file("research/x.md", session_id=SID)
    assert res["path"] == "research/x.md"


async def test_raw_resolves_with_session(root: Path) -> None:
    resp = await vault_routes.vault_read_raw("research/x.md", session_id=SID)
    assert Path(resp.path).name == "x.md"


@pytest.mark.parametrize("bad", ["../etc/passwd", "../../x.md"])
async def test_escape_still_blocked(root: Path, bad: str) -> None:
    with pytest.raises(HTTPException) as exc:
        await vault_routes.vault_read_file(bad, session_id=SID)
    assert exc.value.status_code in (400, 404)


def test_resolve_scoped_cannot_escape_via_session_id(root: Path) -> None:
    assert vault_tool.resolve_scoped("x.md", "../../..") == "x.md"


def test_vault_write_lands_at_requested_path_not_session(root: Path) -> None:
    token = CURRENT_SESSION_ID.set(SID)
    try:
        out = json.loads(vault_tool._tool_vault_write({"path": "notes/y.md", "content": "oi"}))
    finally:
        CURRENT_SESSION_ID.reset(token)
    assert out["path"] == "notes/y.md"
    assert out["link"] == "vault://notes/y.md"
    assert (root / "notes" / "y.md").is_file()
    assert not (root / "sessions" / SID / "notes").exists()


def test_vault_list_shows_real_paths(root: Path) -> None:
    token = CURRENT_SESSION_ID.set(SID)
    try:
        out = json.loads(vault_tool._tool_vault_list({}))
    finally:
        CURRENT_SESSION_ID.reset(token)
    paths = {e["path"] for e in out["entries"]}
    assert f"sessions/{SID}/research/x.md" in paths
    assert "research/x.md" not in paths


def test_vault_read_short_path_returns_real_path(root: Path) -> None:
    token = CURRENT_SESSION_ID.set(SID)
    try:
        out = json.loads(vault_tool._tool_vault_read({"path": "research/x.md"}))
    finally:
        CURRENT_SESSION_ID.reset(token)
    assert out["ok"] is True
    assert out["path"] == f"sessions/{SID}/research/x.md"
