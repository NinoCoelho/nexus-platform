# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Seed das skills do worker — o catálogo que o platform_core lê de verdade.

**Regra inviolável (Nino): o nexus-platform NUNCA usa a pasta `.nexus`** (nem
``~/.nexus``, nem ``<home>/.nexus``). Só `.nexus-platform`. O seed vem SÓ de
``core/skills`` (bundled) para ``<home>/.nexus-platform/skills`` — um único
caminho, uma única fonte. Homes pré-existentes são corrigidas pelo próprio
seed bundled do registry (``_seed_new_builtins`` + sync de frontmatter do
``_sync_builtins``), nunca por leitura de dados legados.

BUG A (bloqueador, vivo 2026-12-13) foi consertado por três peças, TODAS
dentro de `.nexus-platform`:

1. **Layout do bundle corrigido no core** — ``_BUNDLED_SKILLS_DIR`` apontava
   cinco níveis acima (fora do repo); agora aponta ``core/skills``. É o que faz
   o ``_seed_new_builtins`` do platform_core funcionar em homes novas.
2. **Apontamento consistente** (spawn_env) — o gateway resolve o bundle uma
   vez e injeta ``NEXUS_BUILTIN_SKILLS_DIR``/``NEXUS_SKILLS_DIR`` no worker;
   o worker nunca depende de adivinhar o layout.
3. **Sync de frontmatter** (registry) — ``requires:``/``tools:`` upstream
   chegam em homes já semeadas por merge por chave, sem tocar o corpo.

(O git history tem uma versão deste módulo que MIGRAVA dados de
``<home>/.nexus/skills`` — removida por violar a regra acima. Nada destrutivo
ficou: a migração nunca apagava nada e não existe mais.)
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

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


def platform_skills_dir(home_path: str | Path) -> Path:
    """O único diretório de skills do usuário (regra: nunca `.nexus`)."""
    return Path(home_path) / PLATFORM_SKILLS_SUBDIR
