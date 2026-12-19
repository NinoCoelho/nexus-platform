# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Worker skills seed — only `core/skills` (bundled) → `.nexus-platform`.

BUG A (2026-12-13, live): the worker was born with 0 skills because the bundle
(``_BUNDLED_SKILLS_DIR``) pointed outside the repo and the platform_core
catalog is ``<home>/.nexus-platform/skills``. The fix is bundled-only:
a new home and a pre-existing home are both fixed by the registry's own seed
(``_seed_new_builtins`` + frontmatter sync), never by reading legacy
data.

**Inviolable rule (Nino): never `.nexus`** — this file also holds the
test that the seed module references no legacy path at all.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nexus_platform_server.seed_skills import bundled_skills_dir, platform_skills_dir
from platform_core.skills.registry import SkillRegistry

# Mirror of the deployment's platform.toml [workers].seed_skills — the
# lean catalog contract (16 skills).
SEED_SKILLS = (
    "nexus,skill-builder,ontology-curator,web-research,web-scrape,deep-research,"
    "parallel-research,coding-agents,code-review-local,chrome-devtools,markitdown,"
    "summarize-file,data-scripting,scripting-plan,project-kanban,brainstorm"
)
DEV_SKILLS = ("coding-agents", "code-review-local", "chrome-devtools")


@pytest.fixture(autouse=True)
def _isolation(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NEXUS_BUILTIN_SKILLS_DIR", str(bundled_skills_dir()))
    monkeypatch.setenv("NEXUS_SKILLS_SEED_ONLY", SEED_SKILLS)
    monkeypatch.setenv("NEXUS_SKILLS_SKIP_VENV", "1")  # seed without pip (fast)
    monkeypatch.delenv("NEXUS_SKILLS_DIR", raising=False)
    monkeypatch.delenv("NEXUS_PLATFORM_CAPABILITY_STATE", raising=False)
    monkeypatch.setenv("NEXUS_PLATFORM_CAPABILITIES", "")
    monkeypatch.setenv(
        "NEXUS_PLATFORM_CAPABILITY_REASONS",
        json.dumps({"satellite": "needs the satellite app — none connected yet."}),
    )
    yield


def _registry(tmp_path: Path) -> SkillRegistry:
    return SkillRegistry(platform_skills_dir(tmp_path))


def test_bundled_dir_resolves_inside_the_repo() -> None:
    """The corrected default (core/skills, three levels up) must exist —
    this is exactly where the seed used to die (it pointed outside the repo)."""
    bundled = bundled_skills_dir()
    assert bundled is not None and (bundled / "coding-agents" / "SKILL.md").is_file()


def test_fresh_home_seeds_the_16_skills(tmp_path: Path) -> None:
    registry = _registry(tmp_path)

    names = {s.name for s in registry.list()}
    assert len(names) == 16
    assert set(SEED_SKILLS.split(",")) == names
    # Rule: nothing is read or created outside .nexus-platform.
    assert not (tmp_path / ".nexus").exists()


def test_fresh_home_marks_dev_skills_unavailable(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    for name in DEV_SKILLS:
        state = registry.availability(name)
        assert state.available is False
        assert state.kind == "capability"
        assert state.subject == "satellite"
        assert "satellite" in (state.reason or "").lower()


def test_preexisting_home_is_repaired_by_bundled_seed(tmp_path: Path) -> None:
    """Pre-existing home: the bundled seed populates the platform_core dir — without
    reading ANY data from outside it (inviolable rule)."""
    # Simulates a home that the legacy seed touched elsewhere: irrelevant —
    # platform_core doesn't look there.
    (tmp_path / ".nexus" / "skills").mkdir(parents=True)

    registry = _registry(tmp_path)

    assert len(registry.list()) == 16
    for name in DEV_SKILLS:
        assert registry.get(name).requires == ("satellite",)
        assert registry.availability(name).available is False
    assert not (tmp_path / ".nexus" / "skills" / "coding-agents").exists()


def test_second_boot_is_a_no_op(tmp_path: Path) -> None:
    first_files = sorted(p.name for p in _registry(tmp_path).list())
    stamp = {
        s.name: (s.source_dir / "SKILL.md").read_bytes() for s in _registry(tmp_path).list()
    }

    _registry(tmp_path)

    again = sorted(p.name for p in _registry(tmp_path).list())
    assert again == first_files
    for skill in _registry(tmp_path).list():
        assert (skill.source_dir / "SKILL.md").read_bytes() == stamp[skill.name]


def test_spawn_env_pins_the_skill_dirs(monkeypatch, tmp_path: Path) -> None:
    """The gateway injects NEXUS_SKILLS_DIR + NEXUS_BUILTIN_SKILLS_DIR into the worker
    (consistent pointing — the worker doesn't guess the layout)."""
    from nexus_platform_server.spawn_env import build_worker_env

    class _Store:
        def get_plan(self, plan_id: str):
            return None

        def get_user(self, user_id: str):
            return {"id": user_id, "home_path": str(tmp_path / "home")}

        def resolve_credentials_for_user(self, user):
            return []

        def disabled_skills(self, user_id: str) -> list[str]:
            return []

    monkeypatch.setenv("NEXUS_PLATFORM_BRIDGE_TOOLS", "")
    env = build_worker_env(
        type("C", (), {"seed_skills": None, "bridge_tools": [], "data_dir": tmp_path,
                       "cache_dir": tmp_path / "cache", "gateway_base_url": "http://gw",
                       "ipc_dir": tmp_path / "ipc", "default_model": None}),
        _Store(),
        "u1",
        {"id": "u1", "home_path": str(tmp_path / "home")},
        uds_path="/tmp/u1.sock",
        token="tok",
        satellite_status=None,
    )
    assert env["NEXUS_SKILLS_DIR"] == str(platform_skills_dir(tmp_path / "home"))
    assert env["NEXUS_BUILTIN_SKILLS_DIR"] == str(bundled_skills_dir())
