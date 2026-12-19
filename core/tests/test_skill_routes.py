# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Rotas de skill do motor: criar (POST), detalhe com SKILL.md cru, tags e chaves."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import HTTPException

from platform_core.server.routes import chat as routes
from platform_core.skills.registry import SkillRegistry

CONTENT = (
    "---\nname: demo\ndescription: faz coisas\ntags: [web, busca]\n"
    "requires_keys:\n  - name: DEMO_KEY\n    help: chave\n---\n\n# Demo\n"
)


@pytest.fixture()
def registry(monkeypatch, tmp_path: Path) -> SkillRegistry:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NEXUS_BUILTIN_SKILLS_DIR", str(tmp_path / "bundled"))
    d = tmp_path / "skills"
    d.mkdir()
    return SkillRegistry(d)


def test_create_then_detail_exposes_raw_tags_and_keys(registry: SkillRegistry) -> None:
    created = asyncio.run(routes.create_skill(routes.SkillCreate(name="demo", content=CONTENT), registry))
    assert created.trust == "user"
    assert created.raw == CONTENT
    assert created.tags == ["web", "busca"]
    assert [k.name for k in created.requires_keys] == ["DEMO_KEY"]
    assert "---" not in created.body
    listed = asyncio.run(routes.list_skills(registry))
    assert [s.name for s in listed] == ["demo"] and listed[0].tags == ["web", "busca"]


def test_create_conflict_and_invalid(registry: SkillRegistry) -> None:
    asyncio.run(routes.create_skill(routes.SkillCreate(name="demo", content=CONTENT), registry))
    with pytest.raises(HTTPException) as dup:
        asyncio.run(routes.create_skill(routes.SkillCreate(name="demo", content=CONTENT), registry))
    assert dup.value.status_code == 409
    with pytest.raises(HTTPException) as bad:
        asyncio.run(routes.create_skill(routes.SkillCreate(name="Bad Name", content=CONTENT), registry))
    assert bad.value.status_code == 400
