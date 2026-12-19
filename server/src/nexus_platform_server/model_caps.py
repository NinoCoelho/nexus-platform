# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Declared capabilities of a model (NAIE phase 1): reasoning levels,
quality per domain, deployment and routing flags.

Pure helpers, shared by db/routes/proxy — they validate at the edge (admin) and
read tolerantly from the DB (corrupted JSON never takes the catalog down)."""

from __future__ import annotations

import json
from typing import Any

# canonical order: low < medium < high < max
REASONING_LEVELS = ("low", "medium", "high", "max")
QUALITY_DOMAINS = ("coding", "reasoning", "writing", "general")
DEPLOYMENTS = ("local", "cloud", "private")


def normalize_levels(levels: Any) -> list[str]:
    """Validates (ValueError if outside the set), deduplicates and sorts."""
    if levels is None:
        return []
    if not isinstance(levels, (list, tuple, set)):
        raise ValueError("reasoning_levels must be a list")
    bad = [x for x in levels if x not in REASONING_LEVELS]
    if bad:
        raise ValueError(
            f"invalid reasoning_levels {bad!r}; allowed: {list(REASONING_LEVELS)}"
        )
    return [lv for lv in REASONING_LEVELS if lv in levels]


def normalize_quality(quality: Any) -> dict[str, float]:
    """Only the 4 domains, 0 <= v <= 1 (ValueError otherwise)."""
    if quality is None:
        return {}
    if not isinstance(quality, dict):
        raise ValueError("quality must be an object")
    out: dict[str, float] = {}
    for key, val in quality.items():
        if key not in QUALITY_DOMAINS:
            raise ValueError(
                f"invalid quality key {key!r}; allowed: {list(QUALITY_DOMAINS)}"
            )
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"quality.{key} must be a number")
        if not 0 <= float(val) <= 1:
            raise ValueError(f"quality.{key} must be between 0 and 1")
        out[key] = float(val)
    return out


def normalize_deployment(value: Any) -> str:
    if value is None:
        return ""
    if value != "" and value not in DEPLOYMENTS:
        raise ValueError(f"invalid deployment {value!r}; allowed: '', {list(DEPLOYMENTS)}")
    return str(value)


def load_levels(raw: Any) -> list[str]:
    """Tolerant read of the column (JSON text or an already-parsed list)."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        return normalize_levels(data or [])
    except (ValueError, TypeError):
        return []


def load_quality(raw: Any) -> dict[str, float]:
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        return normalize_quality(data or {})
    except (ValueError, TypeError):
        return {}


def deployment_effective(deployment: Any, provider_local: bool) -> str:
    """'' derives from the provider (local → 'local', otherwise 'cloud'); an
    explicit value wins."""
    if deployment in DEPLOYMENTS:
        return str(deployment)
    return "local" if provider_local else "cloud"
