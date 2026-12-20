# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared folders (pure helpers): where they live, who may manage them, the worker overlay.

A shared folder is stored OUTSIDE every user home (``<data_dir>/shared-folders/<id>/``),
so it survives the owner's offboarding and has no single user's disk as its source of
truth. The gateway decides grants; workers get a memory-only ``{name: {path, role}}``
overlay (``NEXUS_PLATFORM_SHARED_MOUNTS`` at spawn, ``PUT /internal/shared-mounts`` live)
and only enforce the role.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .db_parts.shared_folders import ROLE_RANK, SUBJECT_TYPES

ROLES = tuple(ROLE_RANK)
MOUNTS_ENV = "NEXUS_PLATFORM_SHARED_MOUNTS"
_NAME_RE = re.compile(r"^[^\W_][\w .-]{0,63}$")


def valid_name(name: str) -> bool:
    return bool(_NAME_RE.match(name)) and ".." not in name and not name.endswith(".")


def folder_dir(data_dir: Path, folder_id: str) -> Path:
    return Path(data_dir) / "shared-folders" / folder_id


def can_manage(folder: dict[str, Any], user: dict[str, Any], role: str | None) -> bool:
    return user.get("role") == "master" or str(folder["owner_user_id"]) == str(user["id"]) or role == "manager"


def mount_overlay(data_dir: Path, store: Any, user: dict[str, Any]) -> dict[str, dict[str, str]]:
    if user.get("status") not in (None, "active"):
        return {}
    return {
        f["name"]: {"path": str(folder_dir(data_dir, f["id"])), "role": f["role"]}
        for f in store.shared_folders_for_user(user)
    }


def fingerprint(overlay: dict[str, dict[str, str]]) -> str:
    return hashlib.sha256(json.dumps(overlay, sort_keys=True).encode()).hexdigest()[:16]


def valid_subject(store: Any, subject_type: str, subject_id: str) -> bool:
    if subject_type not in SUBJECT_TYPES:
        return False
    if subject_type == "*":
        return subject_id == "*"
    if subject_type == "user":
        return store.get_user(subject_id) is not None
    return store.get_plan(subject_id) is not None
