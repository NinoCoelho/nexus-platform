# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""One-off: move notes out of per-conversation folders into the shared vault.

Before the vault governance rules (``vault_rules``), ``vault_write`` filed a
note under ``sessions/<session id>/<path>`` whenever its top-level folder did
not exist yet. Notes belong to the whole vault (every bot shares it), so this
moves each one to ``<path>`` at the vault root and completes its frontmatter
with ``source: conversation:<session id>``.

Never overwrites: a destination that already exists is reported as a
conflict and the note stays where it is. Conversation exports
(``sessions/<slug>-<id8>.md``, plain files) are not touched — only
``sessions/<32-hex id>/`` folders.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from pathlib import Path

from .vault_rules import ensure_frontmatter

_SID_DIR = re.compile(r"^[0-9a-f]{32}$")
_TEXT_EXTS = {".md", ".mdx", ".markdown"}


@dataclass
class MigrationReport:
    moved: list[tuple[str, str]] = field(default_factory=list)
    conflicts: list[tuple[str, str]] = field(default_factory=list)
    removed_dirs: list[str] = field(default_factory=list)


def migrate_vault(vault_root: Path, *, apply: bool, today: _dt.date | None = None) -> MigrationReport:
    report = MigrationReport()
    sessions = vault_root / "sessions"
    if not sessions.is_dir():
        return report
    today = today or _dt.date.today()
    for sid_dir in sorted(p for p in sessions.iterdir() if p.is_dir() and _SID_DIR.match(p.name)):
        for src in sorted(p for p in sid_dir.rglob("*") if p.is_file()):
            rel = src.relative_to(sid_dir).as_posix()
            dst = vault_root / rel
            src_rel = src.relative_to(vault_root).as_posix()
            if dst.exists():
                report.conflicts.append((src_rel, rel))
                continue
            report.moved.append((src_rel, rel))
            if not apply:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.suffix.lower() in _TEXT_EXTS:
                text = src.read_text(encoding="utf-8")
                dst.write_text(
                    ensure_frontmatter(text, path=rel, source=f"conversation:{sid_dir.name}", today=today),
                    encoding="utf-8",
                )
                src.unlink()
            else:
                src.rename(dst)
        if apply:
            # Remove now-empty folders, deepest first.
            for d in sorted((p for p in sid_dir.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
                if not any(d.iterdir()):
                    d.rmdir()
            if not any(sid_dir.iterdir()):
                sid_dir.rmdir()
                report.removed_dirs.append(sid_dir.relative_to(vault_root).as_posix())
    return report
