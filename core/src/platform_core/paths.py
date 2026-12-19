# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Raiz de estado do platform — `.nexus-platform`, sempre por parâmetro.

Invariante nº 13: nada neste pacote (nem no core) resolve caminho a partir de
`Path.home()`; o home do usuário é injetado pelo caller (supervisor/gateway).
"""

from __future__ import annotations

from pathlib import Path

STATE_DIR_NAME = ".nexus-platform"


def state_dir(user_home: Path) -> Path:
    """Raiz de estado do usuário: `<user_home>/.nexus-platform`."""
    return Path(user_home) / STATE_DIR_NAME


def session_db_path(user_home: Path) -> Path:
    """Banco de sessões do usuário dentro da raiz de estado."""
    return state_dir(user_home) / "sessions.sqlite"
