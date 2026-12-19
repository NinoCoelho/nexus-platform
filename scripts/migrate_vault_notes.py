# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Move notes from per-conversation folders into each user's shared vault.

    uv run --project core python scripts/migrate_vault_notes.py            # dry run
    uv run --project core python scripts/migrate_vault_notes.py --apply

Walks ``~/.nexus-platform/users/*/.nexus-platform/vault`` and runs
``platform_core.vault_migrate.migrate_vault`` on each. The search index picks
the moved files up on its next incremental reindex (worker boot / watcher).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from platform_core.vault_migrate import migrate_vault


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="move the files (default: only show)")
    ap.add_argument("--root", type=Path, default=Path.home() / ".nexus-platform" / "users")
    args = ap.parse_args()

    total = 0
    for vault in sorted(args.root.glob("*/.nexus-platform/vault")):
        user = vault.parts[-3]
        report = migrate_vault(vault, apply=args.apply)
        if not (report.moved or report.conflicts):
            continue
        print(f"== usuário {user}")
        for src, dst in report.moved:
            print(f"  {'movido' if args.apply else 'mover '}  {src}  →  {dst}")
        for src, dst in report.conflicts:
            print(f"  CONFLITO  {src}  (já existe {dst}; ficou onde está)")
        for d in report.removed_dirs:
            print(f"  pasta vazia removida  {d}")
        total += len(report.moved)
    verb = "movidas" if args.apply else "a mover"
    print(f"\n{total} nota(s) {verb}." + ("" if args.apply else " Rode com --apply para executar."))


if __name__ == "__main__":
    main()
