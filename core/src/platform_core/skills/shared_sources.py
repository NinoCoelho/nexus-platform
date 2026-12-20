# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skills shared AT THE SOURCE: another user's skill directory, loaded by reference.

The gateway decides who may use whose skill and delivers ``{name: {path, owner}}`` in
``NEXUS_PLATFORM_SHARED_SKILLS`` at spawn and live via ``PUT /internal/shared-skills``.
Memory-only (never written to the user's own skills dir), so there is no clone to go
stale: the owner's edits apply on the consumer's next reload. The registry treats them as
read-only (``trust="shared"``), runs the static guard on load, and a skill of the same
name in the user's own dir always wins (it is a deliberate fork).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

log = logging.getLogger(__name__)

ENV_VAR = "NEXUS_PLATFORM_SHARED_SKILLS"

_lock = threading.Lock()
_sources: dict[str, dict[str, str]] = {}
_loaded = False


def _parse(raw: Any) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for name, spec in raw.items():
        if isinstance(spec, dict) and isinstance(spec.get("path"), str) and spec["path"]:
            out[str(name)] = {"path": spec["path"], "owner": str(spec.get("owner") or "")}
    return out


def _ensure_loaded() -> None:
    global _loaded
    with _lock:
        if _loaded:
            return
        _loaded = True
        text = os.environ.get(ENV_VAR, "")
        if text:
            try:
                _sources.update(_parse(json.loads(text)))
            except ValueError:
                log.warning("shared skills: %s is not valid JSON; ignored", ENV_VAR)


def set_sources(raw: Any) -> dict[str, list[str]]:
    global _loaded
    new = _parse(raw)
    with _lock:
        _loaded = True
        old = set(_sources)
        diff = {"added": sorted(set(new) - old), "removed": sorted(old - set(new)),
                "kept": sorted(old & set(new))}
        _sources.clear()
        _sources.update(new)
    return diff


def sources() -> dict[str, dict[str, str]]:
    _ensure_loaded()
    with _lock:
        return {k: dict(v) for k, v in _sources.items()}
