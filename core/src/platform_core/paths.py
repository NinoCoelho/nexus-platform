# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Platform state root — `.nexus-platform`, always passed as a parameter.

Invariant no. 13: nothing in this package (or the core) resolves a path from
`Path.home()`; the user's home is injected by the caller (supervisor/gateway).
"""

from __future__ import annotations

from pathlib import Path

STATE_DIR_NAME = ".nexus-platform"


def state_dir(user_home: Path) -> Path:
    """User state root: `<user_home>/.nexus-platform`."""
    return Path(user_home) / STATE_DIR_NAME


def session_db_path(user_home: Path) -> Path:
    """User's sessions database inside the state root."""
    return state_dir(user_home) / "sessions.sqlite"
