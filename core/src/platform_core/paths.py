"""Raiz de estado do platform — `.nexus-platform`, sempre por parâmetro.

Invariante nº 13: nada neste pacote (nem no core) resolve caminho a partir do
home do sistema; o home do usuário é injetado pelo caller (supervisor/gateway).
"""

from __future__ import annotations

from pathlib import Path

from platform_core.home import root

STATE_DIR_NAME = ".nexus-platform"


def state_dir(user_home: Path) -> Path:
    """Raiz de estado do usuário: `<user_home>/.nexus-platform`."""
    return Path(user_home) / STATE_DIR_NAME


def session_db_path(user_home: Path) -> Path:
    """Banco de sessões do usuário dentro da raiz de estado."""
    return state_dir(user_home) / "sessions.sqlite"


__all__ = ["STATE_DIR_NAME", "root", "session_db_path", "state_dir"]
