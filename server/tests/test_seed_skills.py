"""BUG A (2026-12-13, vivo) — o worker nascia com 0 skills.

O platform_core lê ``<home>/.nexus-platform/skills`` (SKILLS_DIR), mas as
homes ao vivo só tinham as 16 skills no seed legado ``<home>/.nexus/skills`` —
e o bundle (_BUNDLED_SKILLS_DIR) apontava para fora do repo, então o
``_seed_new_builtins`` nunca achou o que copiar. Estes testes fixam os dois
caminhos: home NOVA (seed direto do bundle) e home PRÉ-EXISTENTE (migração do
legado + frontmatter do upstream), ambos terminando com as 16 skills do
deployment visíveis e as 3 dev [unavailable] pelo motivo do satélite.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from nexus_platform_server.seed_skills import bundled_skills_dir, migrate_legacy_skills
from platform_core.skills.registry import SkillRegistry

# Espelho do [workers].seed_skills do platform.toml do deployment — o
# contrato de catálogo enxuto (16 skills).
SEED_SKILLS = (
    "nexus,skill-builder,ontology-curator,web-research,web-scrape,deep-research,"
    "parallel-research,coding-agents,code-review-local,chrome-devtools,markitdown,"
    "summarize-file,data-scripting,scripting-plan,project-kanban,brainstorm"
)
DEV_SKILLS = ("coding-agents", "code-review-local", "chrome-devtools")


@pytest.fixture(autouse=True)
def _isolation(monkeypatch, tmp_path: Path):
    """HOME falso, sem env de plataforma sobrando, bundle = repo core/skills."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NEXUS_BUILTIN_SKILLS_DIR", str(bundled_skills_dir()))
    monkeypatch.setenv("NEXUS_SKILLS_SEED_ONLY", SEED_SKILLS)
    monkeypatch.setenv("NEXUS_SKILLS_SKIP_VENV", "1")  # seed sem pip (rápido)
    monkeypatch.delenv("NEXUS_SKILLS_DIR", raising=False)
    monkeypatch.delenv("NEXUS_PLATFORM_CAPABILITY_STATE", raising=False)
    monkeypatch.setenv("NEXUS_PLATFORM_CAPABILITIES", "")
    monkeypatch.setenv(
        "NEXUS_PLATFORM_CAPABILITY_REASONS",
        json.dumps({"satellite": "needs the satellite app — none connected yet."}),
    )
    yield


def _platform_skills_dir(tmp_path: Path) -> Path:
    return tmp_path / ".nexus-platform" / "skills"


def _registry(tmp_path: Path) -> SkillRegistry:
    return SkillRegistry(_platform_skills_dir(tmp_path))


def test_bundled_dir_resolves_inside_the_repo() -> None:
    """O default corrigido (core/skills, três níveis acima) tem que existir —
    era exatamente aqui que o seed morria (apontava fora do repo)."""
    bundled = bundled_skills_dir()
    assert bundled is not None and (bundled / "coding-agents" / "SKILL.md").is_file()


def test_fresh_home_seeds_the_16_skills(tmp_path: Path) -> None:
    assert migrate_legacy_skills(tmp_path) == []  # sem legado, no-op
    registry = _registry(tmp_path)

    names = {s.name for s in registry.list()}
    assert len(names) == 16
    assert set(SEED_SKILLS.split(",")) == names
    assert not (tmp_path / ".nexus").exists()  # legado nunca é criado/tocado


def test_fresh_home_marks_dev_skills_unavailable(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    for name in DEV_SKILLS:
        state = registry.availability(name)
        assert state.available is False
        assert state.kind == "capability"
        assert state.subject == "satellite"
        assert "satellite" in (state.reason or "").lower()


def test_preexisting_home_migrates_legacy_seed(tmp_path: Path) -> None:
    """A situação ao vivo: 16 skills em `.nexus/skills` (seed 12:26, SEM o
    frontmatter novo) e `.nexus-platform` vazio."""
    legacy = tmp_path / ".nexus" / "skills"
    bundled = bundled_skills_dir()
    assert bundled is not None
    for name in SEED_SKILLS.split(","):
        shutil.copytree(bundled / name, legacy / name)
        # Simula o seed de antes das capability tags: remove requires/tools.
        md = legacy / name / "SKILL.md"
        text = md.read_text(encoding="utf-8")
        text = "\n".join(
            line for line in text.splitlines() if not line.startswith(("requires:", "tools:"))
        )
        md.write_text(text, encoding="utf-8")
    _platform_skills_dir(tmp_path).mkdir(parents=True)  # vazio, como ao vivo

    migrated = migrate_legacy_skills(tmp_path)
    assert sorted(migrated) == sorted(SEED_SKILLS.split(","))

    registry = _registry(tmp_path)
    names = {s.name for s in registry.list()}
    assert len(names) == 16
    for name in DEV_SKILLS:
        assert registry.get(name).requires == ("satellite",)  # frontmatter migrou
        assert registry.availability(name).available is False
    # O legado continua intacto — nada é apagado de `.nexus`.
    assert (legacy / "coding-agents" / "SKILL.md").is_file()


def test_preexisting_home_keeps_user_edits(tmp_path: Path) -> None:
    """Corpo editado pelo usuário sobrevive à migração e ao sync."""
    legacy = tmp_path / ".nexus" / "skills" / "deep-research"
    bundled = bundled_skills_dir()
    assert bundled is not None
    shutil.copytree(bundled / "deep-research", legacy)
    md = legacy / "SKILL.md"
    md.write_text(md.read_text(encoding="utf-8") + "\n\nMINHA NOTA LOCAL\n", encoding="utf-8")

    migrate_legacy_skills(tmp_path)
    registry = _registry(tmp_path)

    assert "MINHA NOTA LOCAL" in registry.get("deep-research").body


def test_migration_is_idempotent(tmp_path: Path) -> None:
    legacy = tmp_path / ".nexus" / "skills" / "brainstorm"
    bundled = bundled_skills_dir()
    assert bundled is not None
    shutil.copytree(bundled / "brainstorm", legacy)

    first = migrate_legacy_skills(tmp_path)
    target = _platform_skills_dir(tmp_path) / "brainstorm" / "SKILL.md"
    stamp = target.read_bytes()

    second = migrate_legacy_skills(tmp_path)

    assert first == ["brainstorm"] and second == []
    assert target.read_bytes() == stamp  # destino é dono depois da 1ª cópia


def test_spawn_env_pins_the_skill_dirs(monkeypatch, tmp_path: Path) -> None:
    """O gateway injeta NEXUS_SKILLS_DIR + NEXUS_BUILTIN_SKILLS_DIR no worker
    (apontamento consistente — o worker não adivinha layout)."""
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
    assert env["NEXUS_SKILLS_DIR"] == str(tmp_path / "home" / ".nexus-platform" / "skills")
    assert env["NEXUS_BUILTIN_SKILLS_DIR"] == str(bundled_skills_dir())
