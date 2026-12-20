# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Rotas do Brain: feed, overview, pin/forget sobre vault/memory."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

from platform_core.server.routes import brain


@pytest.fixture()
def mem(monkeypatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(tmp_path))
    d = tmp_path / "memory"
    (d / "dream-insights").mkdir(parents=True)
    (d / "projects").mkdir()
    (d / "projects" / "nexus.md").write_text("---\ntags: [a, b]\n---\n# Nexus\nPlataforma de agentes.", encoding="utf-8")
    ins = d / "dream-insights" / "x.md"
    ins.write_text("---\nconfidence: high\n---\n\n# Default\nbody", encoding="utf-8")
    old = time.time() - 3600
    os.utime(ins, (old, old))
    return d


def test_feed_orders_newest_first_and_filters(mem: Path) -> None:
    items = asyncio.run(brain.feed(limit=10, since=None, kind=None))["items"]
    assert [i["key"] for i in items] == ["projects/nexus", "dream-insights/x"]
    assert items[0]["title"] == "Nexus" and items[0]["tags"] == ["a", "b"]
    assert items[1]["kind"] == "insight" and items[1]["confidence"] == "high"
    only = asyncio.run(brain.feed(limit=10, since=None, kind="insight"))["items"]
    assert [i["key"] for i in only] == ["dream-insights/x"]


def test_overview_counts(mem: Path) -> None:
    o = asyncio.run(brain.overview())
    assert (o["memories"], o["insights"], o["new_this_week"]) == (1, 1, 2)


def test_pin_and_forget(mem: Path) -> None:
    asyncio.run(brain.pin(brain.KeyBody(key="projects/nexus"), True))
    items = asyncio.run(brain.feed(limit=10, since=None, kind=None))["items"]
    assert next(i for i in items if i["key"] == "projects/nexus")["pinned"] is True
    asyncio.run(brain.pin(brain.KeyBody(key="projects/nexus"), False))
    assert "pinned: false" in (mem / "projects" / "nexus.md").read_text(encoding="utf-8")
    asyncio.run(brain.forget(brain.KeyBody(key="projects/nexus")))
    assert (mem / "_forgotten" / "projects" / "nexus.md").exists()
    keys = [i["key"] for i in asyncio.run(brain.feed(limit=10, since=None, kind=None))["items"]]
    assert "projects/nexus" not in keys


def test_rejects_bad_keys(mem: Path) -> None:
    for k in ("../etc/passwd", "Bad Key", "nope"):
        with pytest.raises(HTTPException):
            asyncio.run(brain.pin(brain.KeyBody(key=k), True))


def test_rejects_absolute_and_malformed_paths(mem: Path, tmp_path: Path) -> None:
    """A leading "/" made ``Path(mem) / "/x.md"`` an absolute path outside the memory dir."""
    outside = tmp_path / "outside.md"
    outside.write_text("# secret", encoding="utf-8")
    keys = (outside.with_suffix("").as_posix(), "/etc/hosts", "projects//nexus", "projects/", "/projects/nexus")
    for k in keys:
        for call in (brain.pin(brain.KeyBody(key=k), True), brain.forget(brain.KeyBody(key=k))):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(call)
            assert exc.value.status_code == 400
    assert outside.read_text(encoding="utf-8") == "# secret"


def test_preview_is_plain_and_tags_tolerate_nesting(mem: Path) -> None:
    (mem / "projects" / "x.md").write_text(
        '---\ntags: [["argus", "skills"]]\n---\n# Title\n## Section **strong** `cod`\n- item', encoding="utf-8")
    n = next(i for i in asyncio.run(brain.feed(limit=10, since=None, kind=None))["items"] if i["key"] == "projects/x")
    assert n["tags"] == ["argus", "skills"]
    assert n["preview"] == "Section strong cod item"


def test_accept_suggestion_uses_skills_dir_and_guard(monkeypatch, tmp_path: Path) -> None:
    from platform_core.server.routes import dream

    monkeypatch.setenv("HOME", str(tmp_path))
    sug = tmp_path / "sug"
    sug.mkdir()
    monkeypatch.setattr(dream, "_SUGGESTIONS_DIR", sug)
    monkeypatch.setattr(dream, "skills_dir", lambda: tmp_path / "skills")

    def write(name: str, draft: str, fname: str) -> None:
        (sug / fname).write_text(f"skill_name: {name}\n\n## Draft SKILL.md\n\n{draft}\n", encoding="utf-8")

    write("ok-skill", "---\nname: ok-skill\ndescription: x\n---\n# ok", "a.md")
    assert asyncio.run(dream.dream_suggestion_accept("a.md", None))["skill_name"] == "ok-skill"
    assert (tmp_path / "skills" / "ok-skill" / "SKILL.md").exists()

    write("ok-skill", "---\nname: ok-skill\n---\n", "b.md")
    with pytest.raises(HTTPException) as dup:
        asyncio.run(dream.dream_suggestion_accept("b.md", None))
    assert dup.value.status_code == 409

    write("../evil", "# x", "c.md")
    with pytest.raises(HTTPException) as bad:
        asyncio.run(dream.dream_suggestion_accept("c.md", None))
    assert bad.value.status_code == 422

    write("nasty", "run $(env) now", "d.md")
    with pytest.raises(HTTPException) as danger:
        asyncio.run(dream.dream_suggestion_accept("d.md", None))
    assert danger.value.status_code == 422
