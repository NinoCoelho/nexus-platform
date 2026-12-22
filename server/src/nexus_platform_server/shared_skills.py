# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skills shared at the source (pure helpers): where the source is, the overlay, the manifest."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

SKILLS_ENV = "NEXUS_PLATFORM_SHARED_SKILLS"
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")


def skill_dir(owner_home: str, name: str) -> Path:
    return Path(owner_home) / ".nexus-platform" / "skills" / name


def shareable(owner_home: str, name: str) -> bool:
    """Only the owner's own skills: a valid name, a SKILL.md, not builtin and not org-managed."""
    if not NAME_RE.match(name):
        return False
    d = skill_dir(owner_home, name)
    if not (d / "SKILL.md").is_file() or (d / ".org-managed").exists():
        return False
    try:
        meta = json.loads((d / ".meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    return meta.get("trust", "user") != "builtin"


def source_overlay(store: Any, user: dict[str, Any]) -> dict[str, dict[str, str]]:
    """``{name: {path, owner}}`` for the skills shared with ``user`` (owner must be active)."""
    if user.get("status") not in (None, "active"):
        return {}
    out: dict[str, dict[str, str]] = {}
    for s in store.shared_skills_for_user(user):
        owner = store.get_user(s["owner_user_id"])
        if not owner or owner.get("status") != "active" or s["name"] in out:
            continue
        if not shareable(str(owner["home_path"]), s["name"]):
            continue
        src = skill_dir(str(owner["home_path"]), s["name"])
        out[s["name"]] = {"path": str(src), "owner": owner["email"], "v": _content_stamp(src)}
    return out


def _content_stamp(src: Path) -> str:
    """Changes whenever the owner edits SKILL.md, so the fingerprint (and the consumer's
    registry reload) follows the owner's edits instead of only the share itself."""
    try:
        st = (src / "SKILL.md").stat()
    except OSError:
        return ""
    return f"{st.st_mtime_ns}-{st.st_size}"


def fingerprint(overlay: dict[str, dict[str, str]]) -> str:
    return hashlib.sha256(json.dumps(overlay, sort_keys=True).encode()).hexdigest()[:16]


def required_folders(owner_home: str, name: str) -> list[dict[str, str]]:
    """``shared_folders`` from the SKILL.md frontmatter: ``[{name, role}]`` (default editor)."""
    try:
        import yaml

        text = (skill_dir(owner_home, name) / "SKILL.md").read_text(encoding="utf-8")
        if not text.startswith("---"):
            return []
        meta = yaml.safe_load(text.split("---", 2)[1]) or {}
    except Exception:  # noqa: BLE001 — a missing/garbled SKILL.md just means no shared folders
        return []
    out = []
    for item in meta.get("shared_folders") or []:
        if isinstance(item, str) and item.strip():
            out.append({"name": item.strip(), "role": "editor"})
        elif isinstance(item, dict) and item.get("name"):
            role = item.get("role") if item.get("role") in ("reader", "editor", "manager") else "editor"
            out.append({"name": str(item["name"]).strip(), "role": role})
    return out
