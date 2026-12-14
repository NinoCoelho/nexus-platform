"""Seed das skills do worker — o catálogo que o platform_core lê de verdade.

BUG A (bloqueador, vivo 2026-12-13): o worker lia ``~/.nexus-platform/skills``
(platform_core.config.SKILLS_DIR, sob o HOME do usuário), mas as homes ao vivo
só tinham as 16 skills em ``~/.nexus/skills`` — seed legado do motor antigo. O
registry do platform_core nascia vazio: nenhuma skill no catálogo, capability
tags e credenciais sem efeito real.

Reparo em três peças, sem apagar nada das homes existentes:

1. **Layout do bundle corrigido no core** — ``_BUNDLED_SKILLS_DIR`` apontava
   cinco níveis acima (fora do repo); agora aponta ``core/skills``. É o que faz
   o ``_seed_new_builtins`` do platform_core funcionar em homes novas.
2. **Migração do seed legado** (esta tela) — homes pré-existentes copiam
   ``.nexus/skills`` → ``.nexus-platform/skills`` (cópia, nunca remoção) na
   primeira spawn de plataforma. Skills que existem no bundle viram
   ``trust: builtin``: o corpo (edições do usuário) fica, e o frontmatter
   segue o upstream pelo merge do ``_sync_builtins`` — é assim que o
   ``requires: [satellite]`` chega numa home semeada ANTES da tag existir.
3. **Apontamento consistente** (spawn_env) — o gateway resolve o bundle uma
   vez e injeta ``NEXUS_BUILTIN_SKILLS_DIR``/``NEXUS_SKILLS_DIR`` no worker;
   o worker nunca depende de adivinhar o layout.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

log = logging.getLogger(__name__)

LEGACY_SKILLS_SUBDIR = ".nexus/skills"
PLATFORM_SKILLS_SUBDIR = ".nexus-platform/skills"


def bundled_skills_dir() -> Path | None:
    """Onde estão as skills bundled — override de env, depois o repo.

    O gateway roda do checkout (mesmo venv do worker, ``sys.executable -m
    nexus_platform_worker`` com cwd = raiz do repo), então ``<repo>/core/skills``
    é a fonte canônica em desenvolvimento e no deploy atual.
    """
    override = os.environ.get("NEXUS_BUILTIN_SKILLS_DIR")
    if override:
        path = Path(override).expanduser()
        return path if path.is_dir() else None
    repo_root = Path(__file__).resolve().parents[3]
    path = repo_root / "core" / "skills"
    return path if path.is_dir() else None


def migrate_legacy_skills(home_path: str | Path, bundled: Path | None = None) -> list[str]:
    """Copia o seed legado (``.nexus/skills``) para o dir do platform_core.

    Idempotente e aditivo: skill que já existe no destino não é tocada; nada é
    removido de nenhum dos dois lados. Retorna os nomes migrados.
    """
    home = Path(home_path)
    legacy = home / LEGACY_SKILLS_SUBDIR
    target = home / PLATFORM_SKILLS_SUBDIR
    if not legacy.is_dir():
        return []
    bundled = bundled if bundled is not None else bundled_skills_dir()
    migrated: list[str] = []
    for src in sorted(legacy.iterdir()):
        if not src.is_dir() or not (src / "SKILL.md").is_file():
            continue
        dst = target / src.name
        if dst.exists():
            continue  # nunca sobrescreve — destino é dono depois da 1ª cópia
        try:
            shutil.copytree(src, dst)
        except OSError as exc:
            log.warning("seed: falha ao migrar skill legada %s: %s", src.name, exc)
            continue
        if bundled is not None and (bundled / src.name / "SKILL.md").is_file():
            # Skill bundled semeada pelo motor legado (sem .meta.json): marca
            # builtin para o frontmatter seguir o upstream, mantendo o corpo.
            _mark_builtin(dst)
        migrated.append(src.name)
    if migrated:
        log.info("seed: %d skill(ns) legada(s) migrada(s) para %s", len(migrated), target)
    return migrated


def _mark_builtin(skill_dir: Path) -> None:
    meta_path = skill_dir / ".meta.json"
    meta: dict = {}
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    if not isinstance(meta, dict):
        meta = {}
    if meta.get("trust") == "builtin":
        return
    meta["trust"] = "builtin"
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
