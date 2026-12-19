# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Inviolable rule (Nino): nexus-platform NEVER uses the `.nexus` folder.

Not ``~/.nexus``, not ``<home>/.nexus``, not ``Path.home() / ".nexus"`` — only
``.nexus-platform``. This guard scans the RUNTIME CODE of the packages
(``core/src``, ``server/src``, ``worker/src``, ``web/src``, ``admin/src``,
``core/skills``, ``scripts``, ``chrome``) and FAILS if any ``.nexus`` path
reference other than ``.nexus-platform`` shows up.

Scan rules:
- ``.nexus`` followed by ``-platform`` passes (it is the right path).
- ``.nexus`` followed by [_a-zA-Z0-9-] passes — those are identifiers, not
  paths: module ``nexus_kb``, storage key ``nexusPort``, temp prefix
  ``.nexus_tmp_`` (a single file, not the directory).
- Explicit allowlist, with justification, only for text that does NOT execute.

Added after commit 592e040, whose seed module read/migrated
``<home>/.nexus/skills`` — the migration was removed entirely and the seed now
comes exclusively from ``core/skills`` into ``.nexus-platform``.
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

# Runtime packages + artifacts that run on the user machine.
_SCAN_DIRS = (
    "core/src",
    "server/src",
    "worker/src",
    "web/src",
    "admin/src",
    "satellite",
    "core/skills",
    "scripts",
    "chrome",
)
_SCAN_SUFFIXES = {".py", ".md", ".ts", ".tsx", ".js", ".mjs", ".rs", ".sh", ".toml", ".json"}

# `.nexus` NOT followed by an identifier continuation and NOT followed by
# "-platform" = legacy filesystem path.
_VIOLATION = re.compile(r"\.nexus(?![a-zA-Z0-9_-])")

# Text that does not execute, justified case by case (the rule is about
# filesystem paths; documentation copied from the nexus blueprint is not runtime).
_ALLOWLIST = {
    # README copied from the nexus blueprint describing the original product.
    "core/src/platform_core/routing/README.md",
    # Docstring that DECLARES the rule itself (must cite the forbidden path).
    "server/src/nexus_platform_server/seed_skills.py",
    # Guard test: cites the forbidden path in order to forbid it.
    "core/tests/test_home_dir_rule.py",
}


def test_no_legacy_nexus_dir_in_runtime_code() -> None:
    offenders: list[str] = []
    for scan_dir in _SCAN_DIRS:
        root = _REPO / scan_dir
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix not in _SCAN_SUFFIXES:
                continue
            rel = path.relative_to(_REPO).as_posix()
            if "__pycache__" in rel or "node_modules" in rel or "/vendor/" in rel:
                continue
            if rel in _ALLOWLIST:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if _VIOLATION.search(line):
                    offenders.append(f"{rel}:{lineno}: {line.strip()[:120]}")
    assert not offenders, (
        "RULE VIOLATED: runtime code references the '.nexus' folder "
        "(only '.nexus-platform' is allowed):\n" + "\n".join(offenders[:40])
    )


def test_platform_core_default_is_nexus_platform() -> None:
    """platform_core SKILLS_DIR starts out pointing at .nexus-platform."""
    import inspect

    from platform_core import config as core_config

    src = inspect.getsource(core_config)
    assert "~/.nexus-platform/skills" in src
    assert not re.search(r"~/.nexus(?![a-zA-Z0-9_-])", src)
