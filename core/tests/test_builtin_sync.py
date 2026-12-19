# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Builtin skill sync — upstream frontmatter reaches already-seeded homes.

§14.1 caught this gap: ``requires: [satellite]`` only ever appeared in homes
seeded *after* the tag existed, because ``_sync_builtins`` synced
``requirements.txt`` and nothing else. The merge is per key and must never
clobber user edits — these tests pin all four cases.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from platform_core.skills.registry import SkillRegistry


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NEXUS_BUILTIN_SKILLS_DIR", str(tmp_path / "bundled"))
    yield


def _bundled(root: Path, name: str, front: str, body: str = "upstream body") -> Path:
    skill_dir = root / "bundled" / name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: does {name} things\n{front}---\n\n{body}\n",
        encoding="utf-8",
    )
    return skill_dir


def _installed(
    root: Path, name: str, front: str, body: str = "installed body", trust: str = "builtin"
) -> Path:
    skill_dir = root / "skills" / name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: does {name} things\n{front}---\n\n{body}\n",
        encoding="utf-8",
    )
    (skill_dir / ".meta.json").write_text(json.dumps({"trust": trust}), encoding="utf-8")
    return skill_dir


def _marker(root: Path, payload: dict) -> None:
    (root / "skills").mkdir(parents=True, exist_ok=True)
    (root / "skills" / ".seeded-builtins.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )


def _body(path: Path) -> str:
    raw = (path / "SKILL.md").read_text(encoding="utf-8")
    return raw.split("---", 2)[2]


def test_new_seed_records_a_frontmatter_baseline(tmp_path: Path) -> None:
    _bundled(tmp_path, "alpha", "requires: [satellite]\n")
    SkillRegistry(tmp_path / "skills")

    marker = json.loads((tmp_path / "skills" / ".seeded-builtins.json").read_text("utf-8"))
    assert marker["seeded"] == ["alpha"]
    assert marker["frontmatter"]["alpha"]["requires"] == ["satellite"]


def test_legacy_home_gains_new_upstream_key(tmp_path: Path) -> None:
    """The actual bug: marker before the tag existed, installed copy without it."""
    _bundled(tmp_path, "alpha", "requires: [satellite]\ntools: [terminal]\n")
    dest = _installed(tmp_path, "alpha", front="")
    _marker(tmp_path, {"seeded": ["alpha"]})  # legacy shape: no frontmatter map

    registry = SkillRegistry(tmp_path / "skills")

    skill = registry.get("alpha")
    assert skill.requires == ("satellite",)
    assert skill.tools == ("terminal",)
    assert "installed body" in _body(dest)  # body untouched


def test_legacy_home_never_overwrites_an_existing_key(tmp_path: Path) -> None:
    """Without a baseline there is no way to know if the copy is the user's — leave it alone."""
    _bundled(tmp_path, "alpha", front="")
    dest = _installed(tmp_path, "alpha", front="")
    raw = (dest / "SKILL.md").read_text(encoding="utf-8").replace(
        "does alpha things", "MY OWN DESCRIPTION"
    )
    (dest / "SKILL.md").write_text(raw, encoding="utf-8")
    _marker(tmp_path, {"seeded": ["alpha"]})

    registry = SkillRegistry(tmp_path / "skills")
    assert registry.get("alpha").description == "MY OWN DESCRIPTION"


def test_user_edit_is_kept_when_upstream_changes(tmp_path: Path) -> None:
    _bundled(tmp_path, "alpha", front="")
    dest = _installed(tmp_path, "alpha", front="")
    raw = (dest / "SKILL.md").read_text(encoding="utf-8").replace(
        "does alpha things", "edited by me"
    )
    (dest / "SKILL.md").write_text(raw, encoding="utf-8")
    _marker(
        tmp_path,
        {
            "seeded": ["alpha"],
            "frontmatter": {"alpha": {"name": "alpha", "description": "does alpha things"}},
        },
    )

    registry = SkillRegistry(tmp_path / "skills")
    assert registry.get("alpha").description == "edited by me"


def test_untouched_key_follows_upstream(tmp_path: Path) -> None:
    _bundled(tmp_path, "alpha", front="requires: [satellite]\n")
    dest = _installed(tmp_path, "alpha", front="")
    _marker(
        tmp_path,
        {
            "seeded": ["alpha"],
            "frontmatter": {"alpha": {"name": "alpha", "description": "does alpha things"}},
        },
    )

    registry = SkillRegistry(tmp_path / "skills")
    assert registry.get("alpha").requires == ("satellite",)
    assert "installed body" in _body(dest)


def test_user_edited_body_survives_a_frontmatter_sync(tmp_path: Path) -> None:
    _bundled(tmp_path, "alpha", front="requires: [satellite]\n")
    dest = _installed(tmp_path, "alpha", front="", body="my local notes\nmore")
    _marker(tmp_path, {"seeded": ["alpha"]})

    registry = SkillRegistry(tmp_path / "skills")
    assert registry.get("alpha").requires == ("satellite",)
    assert "my local notes" in _body(dest)
    assert "upstream body" not in _body(dest)


def test_user_override_is_never_touched(tmp_path: Path) -> None:
    _bundled(tmp_path, "alpha", front="requires: [satellite]\n")
    dest = _installed(tmp_path, "alpha", front="", trust="user")
    _marker(tmp_path, {"seeded": ["alpha"]})

    registry = SkillRegistry(tmp_path / "skills")
    assert registry.get("alpha").requires == ()
    assert "requires" not in (dest / "SKILL.md").read_text(encoding="utf-8")


def test_second_boot_is_a_no_op(tmp_path: Path) -> None:
    _bundled(tmp_path, "alpha", front="requires: [satellite]\n")
    SkillRegistry(tmp_path / "skills")
    first = (tmp_path / "skills" / "alpha" / "SKILL.md").read_bytes()

    SkillRegistry(tmp_path / "skills")
    assert (tmp_path / "skills" / "alpha" / "SKILL.md").read_bytes() == first


def test_bundled_default_points_at_repo_core_skills() -> None:
    """BUG A: the default lived five levels up (outside the repo) and the worker's
    seed was born empty. It must point to core/skills of the checkout."""
    from platform_core.skills.registry import _BUNDLED_SKILLS_DIR

    assert (_BUNDLED_SKILLS_DIR / "coding-agents" / "SKILL.md").is_file()
