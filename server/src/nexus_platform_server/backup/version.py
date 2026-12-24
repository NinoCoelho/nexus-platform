# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Code version of the running checkout, to refuse restoring into older code."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

_PACKAGE_DIR = Path(__file__).resolve().parent
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def _git(*args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(_PACKAGE_DIR), *args], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None


def current() -> dict[str, str]:
    out = {"tag": "", "commit": ""}
    head = _git("rev-parse", "HEAD")
    if head and head.returncode == 0:
        out["commit"] = head.stdout.strip()
    tag = _git("describe", "--tags", "--exact-match", "--match", "v*", "HEAD")
    if tag and tag.returncode == 0:
        out["tag"] = tag.stdout.strip()
    return out


def is_newer_than_installed(backup: dict[str, str], installed: dict[str, str] | None = None) -> bool:
    """True when the backup was made by code the installed checkout does not contain."""
    installed = installed if installed is not None else current()
    theirs, ours = _TAG.match(backup.get("tag", "")), _TAG.match(installed.get("tag", ""))
    if theirs and ours:
        return tuple(map(int, theirs.groups())) > tuple(map(int, ours.groups()))
    commit = backup.get("commit", "")
    if not re.fullmatch(r"[0-9a-f]{7,40}", commit) or commit == installed.get("commit"):
        return False
    probe = _git("merge-base", "--is-ancestor", commit, "HEAD")
    # no git (deploy artifact): cannot tell, do not block a disaster recovery
    return bool(probe and probe.returncode != 0 and installed.get("commit"))
