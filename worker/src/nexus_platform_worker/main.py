"""Entrypoint do worker — spawnado pelo supervisor do gateway com HOME redirecionado.

Fase 1 substitui este stub pelo boot real (loop do nexus com HOME=<home do
usuário> e registry conforme docs/tools-classification.md). O stub valida o
contrato de spawn desde já: sem env do supervisor, o worker não sobe.
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    user_id = os.environ.get("NEXUS_USER_ID")
    user_home = os.environ.get("NEXUS_USER_HOME")
    if not user_id or not user_home:
        print(
            "worker: NEXUS_USER_ID e NEXUS_USER_HOME devem ser definidos pelo supervisor",
            file=sys.stderr,
        )
        return 2
    print(
        f"worker: stub pronto (user={user_id} home={user_home}) — loop real entra na fase 1"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
