# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Seed of the worker skills — the catalog that platform_core actually reads.

**Inviolable rule (Nino): nexus-platform NEVER uses the `.nexus` folder** (neither
``~/.nexus`` nor ``<home>/.nexus``). Only `.nexus-platform`. The seed comes ONLY from
``core/skills`` (bundled) to ``<home>/.nexus-platform/skills`` — a single
path, a single source. Pre-existing homes are fixed by the registry's own
bundled seed (``_seed_new_builtins`` + frontmatter sync of
``_sync_builtins``), never by reading legacy data.

BUG A (blocker, live 2026-12-13) was fixed by three pieces, ALL
inside `.nexus-platform`:

1. **Bundle layout fixed in the core** — ``_BUNDLED_SKILLS_DIR`` pointed
   five levels up (outside the repo); now it points to ``core/skills``. It is what makes
   platform_core's ``_seed_new_builtins`` work on new homes.
2. **Consistent pointing** (spawn_env) — the gateway resolves the bundle once
   and injects ``NEXUS_BUILTIN_SKILLS_DIR``/``NEXUS_SKILLS_DIR`` into the worker;
   the worker never depends on guessing the layout.
3. **Frontmatter sync** (registry) — upstream ``requires:``/``tools:``
   reach already-seeded homes by per-key merge, without touching the body.

(The git history has a version of this module that MIGRATED data from
``<home>/.nexus/skills`` — removed for violating the rule above. Nothing destructive
was left: the migration never deleted anything and no longer exists.)
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

PLATFORM_SKILLS_SUBDIR = ".nexus-platform/skills"


def bundled_skills_dir() -> Path | None:
    """Where the bundled skills are — env override, then the repo.

    The gateway runs from the checkout (same venv as the worker, ``sys.executable -m
    nexus_platform_worker`` with cwd = repo root), so ``<repo>/core/skills``
    is the canonical source in development and in the current deploy.
    """
    override = os.environ.get("NEXUS_BUILTIN_SKILLS_DIR")
    if override:
        path = Path(override).expanduser()
        return path if path.is_dir() else None
    repo_root = Path(__file__).resolve().parents[3]
    path = repo_root / "core" / "skills"
    return path if path.is_dir() else None


def platform_skills_dir(home_path: str | Path) -> Path:
    """The user's only skills directory (rule: never `.nexus`)."""
    return Path(home_path) / PLATFORM_SKILLS_SUBDIR
