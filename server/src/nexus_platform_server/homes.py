"""Homes de usuário — USER_HOME + validação realpath estrita (invariante nº 9)."""

from __future__ import annotations

from pathlib import Path

from .config import PlatformConfig


def user_home_path(config: PlatformConfig, user_id: str) -> Path:
    home = config.users_dir / user_id
    return home


def ensure_user_home(config: PlatformConfig, user_id: str) -> Path:
    home = user_home_path(config, user_id)
    (home / ".nexus").mkdir(parents=True, exist_ok=True)
    return home


def resolve_safe(user_home: Path, rel: str) -> Path:
    """Resolve `rel` dentro de `user_home` com realpath estrito.

    Path traversal via skill/attachment/extrator NÃO sai do home (invariante
    nº 9). Levanta PermissionError em escape.
    """
    base = user_home.resolve()
    candidate = (base / rel).resolve()
    if candidate != base and base not in candidate.parents:
        raise PermissionError(f"path escapes user home: {rel!r}")
    return candidate
