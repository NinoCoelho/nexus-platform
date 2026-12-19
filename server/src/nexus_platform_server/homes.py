# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""User homes — USER_HOME + strict realpath validation (invariant #9)."""

from __future__ import annotations

from pathlib import Path

from .config import PlatformConfig

USER_MD_TEMPLATE = """# {name}

You are {name}'s personal assistant on Nexus Platform.

Style: direct and practical, in the user's language. Use the vault for notes and
projects, prefer short answers with clear next steps, and ask when essential
context is missing.
"""


def user_home_path(config: PlatformConfig, user_id: str) -> Path:
    home = config.users_dir / user_id
    return home


def ensure_user_home(
    config: PlatformConfig, user_id: str, display_name: str | None = None
) -> Path:
    """Creates the user's home with the `.nexus-platform` state root and the
    seed persona (USER.md) — the engine uses the existing persona instead of the default."""
    home = user_home_path(config, user_id)
    state = home / ".nexus-platform"
    state.mkdir(parents=True, exist_ok=True)
    user_md = state / "USER.md"
    if not user_md.exists():
        name = (display_name or user_id).split("@")[0]
        user_md.write_text(USER_MD_TEMPLATE.format(name=name), encoding="utf-8")
    return home


def resolve_safe(user_home: Path, rel: str) -> Path:
    """Resolves `rel` inside `user_home` with strict realpath.

    Path traversal via skill/attachment/extractor does NOT leave the home (invariant
    #9). Raises PermissionError on escape.
    """
    base = user_home.resolve()
    candidate = (base / rel).resolve()
    if candidate != base and base not in candidate.parents:
        raise PermissionError(f"path escapes user home: {rel!r}")
    return candidate
