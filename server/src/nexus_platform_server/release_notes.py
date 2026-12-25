# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Release notes built from commit subjects (pure: no git, no I/O).

Releases are annotated tags and the host only has git access to the repo (not
the GitHub API), so the notes are the conventional commits of each release
grouped into features / fixes / other.
"""

from __future__ import annotations

import re
from typing import Iterable

_CONVENTIONAL = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]*)\))?!?:\s*(?P<text>.+)$")
_GROUPS = {"feat": "features", "fix": "fixes"}


def version_key(tag: str) -> tuple[int, ...]:
    """Numeric sort key of a `vX.Y.Z` tag."""
    return tuple(int(n) for n in re.findall(r"\d+", tag))


def group_subjects(subjects: Iterable[str]) -> dict[str, list[dict[str, str]]]:
    """Commit subjects → {features, fixes, other}; release commits are dropped."""
    groups: dict[str, list[dict[str, str]]] = {"features": [], "fixes": [], "other": []}
    for subject in subjects:
        subject = subject.strip()
        if not subject or subject.startswith("release:"):
            continue
        m = _CONVENTIONAL.match(subject)
        if m is None:
            groups["other"].append({"scope": "", "text": subject})
            continue
        group = _GROUPS.get(m["type"], "other")
        groups[group].append({"scope": m["scope"] or "", "text": m["text"]})
    return groups
