# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Host (gateway) policy read by the worker: group permissions and global config.

The gateway writes, into the same live state file as the capabilities
(``NEXUS_PLATFORM_CAPABILITY_STATE``), two extra sections:

* ``features`` — the user's group permissions (``can_voice``,
  ``can_yolo_session``, ``can_yolo_jobs``…). Missing key = the host has no opinion.
* ``global`` — infrastructure config set by the admin (``voice``), which
  overrides whatever the user has in their own ``config.toml``.

Without the file (standalone core / tests) nothing is restricted or overridden.
The file is re-read when mtime/size change, so changing the group takes effect on the
next turn, with no respawn.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

CAPABILITY_STATE_ENV = "NEXUS_PLATFORM_CAPABILITY_STATE"

_cache: tuple[str, int, int, dict[str, Any]] | None = None


def _state() -> dict[str, Any]:
    global _cache
    raw = os.environ.get(CAPABILITY_STATE_ENV)
    if not raw:
        return {}
    path = Path(raw)
    try:
        st = path.stat()
    except OSError:
        _cache = None
        return {}
    key = (str(path), st.st_mtime_ns, st.st_size)
    if _cache is not None and _cache[:3] == key:
        return _cache[3]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    _cache = (*key, data)
    return data


def feature_allowed(key: str) -> bool:
    """Does the group allow ``key``? No host opinion → allowed (standalone)."""
    features = _state().get("features")
    if not isinstance(features, dict) or key not in features:
        return True
    return bool(features[key])


def features() -> dict[str, bool]:
    """Snapshot of the permissions the host declared (for the UI)."""
    raw = _state().get("features")
    if not isinstance(raw, dict):
        return {}
    return {str(k): bool(v) for k, v in raw.items()}


def global_section(name: str) -> dict[str, Any] | None:
    """Admin's global config for ``name`` (e.g. ``voice``), or ``None``."""
    section = _state().get("global")
    if not isinstance(section, dict):
        return None
    value = section.get(name)
    return value if isinstance(value, dict) and value else None


def managed() -> bool:
    """Is a gateway governing this worker (live state present)?"""
    return bool(os.environ.get(CAPABILITY_STATE_ENV)) and bool(_state())


# /api/config branches that are organization infrastructure: with a gateway, the
# user does not write them (providers/models come from the admin's catalog).
ADMIN_ONLY_CONFIG_BRANCHES = ("providers", "models", "delegate", "browser")

# Agent limits the admin can pin (temperature stays personal).
AGENT_LIMIT_KEYS = (
    "max_iterations",
    "max_iterations_scheduled",
    "background_reasoning",
    "card_max_iterations",
    "card_max_retries",
    "auto_compact_threshold_pct",
    "auto_continue_max",
    "length_retry_max",
    "empty_retry_max",
    "prompt_cache",
    "history_recall",
)


# Voice is admin-only when there is a gateway: these keys never come from the user's
# config.toml; without an admin value the system default applies (config_schema).
VOICE_ADMIN_KEYS: dict[str, tuple[str, ...]] = {
    "transcription": ("mode", "model", "language", "device", "compute_type"),
    "tts": ("enabled", "ack_enabled"),
}


def voice_overrides(section: str, defaults: dict[str, Any]) -> dict[str, Any]:
    """Voice values imposed on the user: system default + what the admin set.

    ``defaults`` are the branch's factory values (``Model().model_dump()``).
    Outside a gateway (standalone) returns ``{}`` — the user stays free.
    """
    if not managed():
        return {}
    admin = (global_section("voice") or {}).get(section)
    admin = admin if isinstance(admin, dict) else {}
    keys = VOICE_ADMIN_KEYS.get(section, ())
    out = {k: defaults[k] for k in keys if k in defaults}
    out.update({k: v for k, v in admin.items() if k != "remote"})
    return out
