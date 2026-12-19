# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skills de organização — materialização no home do usuário (§7).

O control plane é o dono do catálogo org: uma skill visível ao usuário (grant
individual ∪ acesso por grupo/todos) aparece no home dele, uma revogada
desaparece no sync seguinte. O sync só toca diretórios que ELE criou
(marcador `.org-managed`): skill do próprio usuário nunca é sobrescrita nem
apagada, mesmo com nome igual ao de uma skill org.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ORG_MARKER = ".org-managed"


def sync_org_skills(config: Any, store: Any, user_id: str, home_path: str) -> None:
    """Materializa skills org visíveis ao usuário no home dele (§7)."""
    org_dir = config.data_dir / "org-skills"
    if not org_dir.exists():
        return
    user = store.get_user(user_id) or {"id": user_id}
    visible = set(store.effective_org_skills({**user, "id": user_id}))
    user_skills = Path(home_path) / ".nexus-platform" / "skills"
    user_skills.mkdir(parents=True, exist_ok=True)
    for skill_dir in org_dir.iterdir():
        if not skill_dir.is_dir():
            continue
        dst = user_skills / skill_dir.name
        managed = (dst / ORG_MARKER).exists()
        if skill_dir.name in visible:
            if dst.exists() and not managed:
                # home materializado antes do marcador: idêntico ao org = nosso
                try:
                    same = (dst / "SKILL.md").read_text(encoding="utf-8") == (
                        skill_dir / "SKILL.md"
                    ).read_text(encoding="utf-8")
                except OSError:
                    same = False
                if same:
                    (dst / ORG_MARKER).write_text("", encoding="utf-8")
                    continue
                log.warning("org-skill %s: skill do usuário homônima preservada", skill_dir.name)
                continue
            src_md = skill_dir / "SKILL.md"
            dst_md = dst / "SKILL.md"
            needs = not dst_md.exists()
            if not needs and src_md.exists():
                needs = src_md.read_text(encoding="utf-8") != dst_md.read_text(encoding="utf-8")
            if needs:
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(skill_dir, dst)
                (dst / ORG_MARKER).write_text("", encoding="utf-8")
        elif managed:
            shutil.rmtree(dst)
