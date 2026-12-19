# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Managed data files (``nexus/knowledge.md``) follow upstream when unedited.

The nexus skill's knowledge base was seeded once, so installed homes kept a stale
KB forever. ``_sync_builtins`` now re-copies it when the installed file is still
what we shipped, and keeps it when the user edited it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from platform_core.skills import registry as reg
from platform_core.skills.registry import SkillRegistry, _file_hash

KEY = "nexus/knowledge.md"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NEXUS_BUILTIN_SKILLS_DIR", str(tmp_path / "bundled"))
    yield


def _skill(root: Path, kb: str, *, installed: bool, trust: str = "builtin") -> Path:
    base = root / ("skills" if installed else "bundled") / "nexus"
    base.mkdir(parents=True, exist_ok=True)
    (base / "SKILL.md").write_text(
        "---\nname: nexus\ndescription: answers nexus questions\n---\n\nbody\n", encoding="utf-8"
    )
    (base / "knowledge.md").write_text(kb, encoding="utf-8")
    if installed:
        (base / ".meta.json").write_text(json.dumps({"trust": trust}), encoding="utf-8")
    return base


def _marker(root: Path, **extra) -> None:
    (root / "skills").mkdir(parents=True, exist_ok=True)
    (root / "skills" / ".seeded-builtins.json").write_text(
        json.dumps({"seeded": ["nexus"], **extra}), encoding="utf-8"
    )


def _read_marker(root: Path) -> dict:
    return json.loads((root / "skills" / ".seeded-builtins.json").read_text("utf-8"))


def test_fresh_seed_records_hash(tmp_path: Path) -> None:
    _skill(tmp_path, "## a\nnew\n", installed=False)
    SkillRegistry(tmp_path / "skills")
    assert _read_marker(tmp_path)["managed_files"][KEY] == _file_hash(
        tmp_path / "bundled/nexus/knowledge.md"
    )


def test_unedited_copy_is_updated(tmp_path: Path) -> None:
    _skill(tmp_path, "## a\nnew\n", installed=False)
    dest = _skill(tmp_path, "## a\nold\n", installed=True)
    _marker(tmp_path, managed_files={KEY: _file_hash(dest / "knowledge.md")})

    SkillRegistry(tmp_path / "skills")

    assert (dest / "knowledge.md").read_text(encoding="utf-8") == "## a\nnew\n"
    assert _read_marker(tmp_path)["managed_files"][KEY] == _file_hash(dest / "knowledge.md")


def test_user_edit_is_preserved(tmp_path: Path) -> None:
    _skill(tmp_path, "## a\nnew\n", installed=False)
    dest = _skill(tmp_path, "## a\nMY EDIT\n", installed=True)
    _marker(tmp_path, managed_files={KEY: "0123456789abcdef"})  # last shipped != current  # gitleaks:allow (fake hash fixture)

    SkillRegistry(tmp_path / "skills")

    assert (dest / "knowledge.md").read_text(encoding="utf-8") == "## a\nMY EDIT\n"


def test_legacy_home_matching_known_shipped_hash_is_updated(tmp_path: Path, monkeypatch) -> None:
    _skill(tmp_path, "## a\nnew\n", installed=False)
    dest = _skill(tmp_path, "## a\nold shipped\n", installed=True)
    _marker(tmp_path)  # no managed_files baseline (home predates the feature)
    monkeypatch.setitem(
        reg._KNOWN_SHIPPED_HASHES, KEY, frozenset({_file_hash(dest / "knowledge.md")})
    )

    SkillRegistry(tmp_path / "skills")

    assert (dest / "knowledge.md").read_text(encoding="utf-8") == "## a\nnew\n"


def test_legacy_home_with_unknown_content_is_kept(tmp_path: Path) -> None:
    _skill(tmp_path, "## a\nnew\n", installed=False)
    dest = _skill(tmp_path, "## a\ncustom\n", installed=True)
    _marker(tmp_path)

    SkillRegistry(tmp_path / "skills")

    assert (dest / "knowledge.md").read_text(encoding="utf-8") == "## a\ncustom\n"


def test_user_override_skill_is_left_alone(tmp_path: Path) -> None:
    _skill(tmp_path, "## a\nnew\n", installed=False)
    dest = _skill(tmp_path, "## a\nold\n", installed=True, trust="user")
    _marker(tmp_path, managed_files={KEY: _file_hash(dest / "knowledge.md")})

    SkillRegistry(tmp_path / "skills")

    assert (dest / "knowledge.md").read_text(encoding="utf-8") == "## a\nold\n"


def test_marker_rewrite_keeps_managed_files(tmp_path: Path) -> None:
    """Other marker writers (seeding a new skill) must not drop the hash map."""
    dest = _skill(tmp_path, "## a\nsame\n", installed=True)
    _skill(tmp_path, "## a\nsame\n", installed=False)
    _marker(tmp_path, managed_files={KEY: _file_hash(dest / "knowledge.md")})
    other = tmp_path / "bundled" / "other"
    other.mkdir()
    (other / "SKILL.md").write_text(
        "---\nname: other\ndescription: another skill\n---\n\nbody\n", encoding="utf-8"
    )

    SkillRegistry(tmp_path / "skills")

    assert KEY in _read_marker(tmp_path)["managed_files"]
