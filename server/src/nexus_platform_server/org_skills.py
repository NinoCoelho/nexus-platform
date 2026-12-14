"""Skills de organização — materialização no home do usuário (§7).

O control plane é o dono do catálogo org: uma skill concedida aparece no home
do usuário, uma revogada desaparece no sync seguinte. Skills authored pelo
próprio usuário nunca são tocadas (o sync só mexe em nomes org).
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


def sync_org_skills(config: Any, store: Any, user_id: str, home_path: str) -> None:
    """Materializa skills org concedidas no home do usuário (§7).

    Concedida nova/atualizada ⇒ copia; revogada ⇒ remove (sync seguinte).
    """
    org_dir = config.data_dir / "org-skills"
    if not org_dir.exists():
        return
    granted = set(store.granted_skills(user_id))
    user_skills = Path(home_path) / ".nexus-platform" / "skills"
    user_skills.mkdir(parents=True, exist_ok=True)
    for skill_dir in org_dir.iterdir():
        if not skill_dir.is_dir():
            continue
        dst = user_skills / skill_dir.name
        if skill_dir.name in granted:
            src_md = skill_dir / "SKILL.md"
            dst_md = dst / "SKILL.md"
            needs = not dst.exists() or not dst_md.exists()
            if not needs and src_md.exists():
                needs = src_md.read_text(encoding="utf-8") != dst_md.read_text(encoding="utf-8")
            if needs:
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(skill_dir, dst)
        elif dst.exists():
            shutil.rmtree(dst)
