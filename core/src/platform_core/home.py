# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Nexus home directory resolution.

In single-user mode (the default) every path resolves to ``~/.nexus-platform/`` directly —
identical to the pre-multi-user behaviour.  In multi-user mode each user gets
an isolated subtree at ``~/.nexus-platform/users/<user_id>/``.

The switch is driven entirely by the ``CURRENT_USER_ID`` ContextVar set by the
multi-user auth middleware.  When it is ``None`` (single-user, or a test that
doesn't set it) the early-return fires and no per-user logic runs.
"""

from __future__ import annotations

from contextvars import ContextVar
import os
from pathlib import Path

_ROOT = Path(os.path.expanduser("~")) / ".nexus-platform"

_USER_HOME_DIR: ContextVar[Path | None] = ContextVar(
    "nexus_user_home_dir", default=None,
)


def set_user_home(path: Path | None) -> None:
    _USER_HOME_DIR.set(path)


def _base() -> Path:
    p = _USER_HOME_DIR.get(None)
    if p is not None:
        return p
    return _ROOT


def root() -> Path:
    return _base()


def _vault_dir() -> Path:
    """``<home>/vault``, or ``$NEXUS_VAULT_DIR`` when set (test isolation)."""
    override = os.environ.get("NEXUS_VAULT_DIR")
    if override:
        return Path(override)
    return _base() / "vault"


def vault_root() -> Path:
    p = _vault_dir()
    p.mkdir(parents=True, exist_ok=True)
    return p


def sessions_db() -> Path:
    return _base() / "sessions.sqlite"


def routing_costs_db() -> Path:
    return _base() / "routing_costs.db"


def skills_dir() -> Path:
    return _base() / "skills"


def dream_db() -> Path:
    return _base() / "dream_state.sqlite"


def memory_dir() -> Path:
    return _base() / "memory"


def memory_index_db() -> Path:
    return _base() / "memory" / "_index" / "memory.sqlite"


def vault_index_db() -> Path:
    return _base() / "vault_index.sqlite"


def csv_cache_dir() -> Path:
    """Derived Parquet copies of vault CSVs (see ``vault_csv``). Safe to delete."""
    return _base() / "cache" / "csv-parquet"


def vault_meta_db() -> Path:
    return _base() / "vault_meta.sqlite"


def vault_history_dir() -> Path:
    return _base() / ".vault-history"


def vault_history_cursors() -> Path:
    return _base() / ".vault-history-cursors.json"


def vault_tool_cache() -> Path:
    return _vault_dir() / ".tool-cache"


def vault_session_memory() -> Path:
    return _vault_dir() / ".session-memory"


def vault_coordinator() -> Path:
    return _vault_dir() / ".coordinator"


def dreams_dir() -> Path:
    return _vault_dir() / "dreams"


def dream_suggestions_dir() -> Path:
    return _vault_dir() / "dreams" / "suggestions"


def dream_insights_dir() -> Path:
    return _vault_dir() / "memory" / "dream-insights"


def precomputed_dir() -> Path:
    return _vault_dir() / "memory" / "precomputed"


def trajectories_dir() -> Path:
    return _base() / "trajectories"


def venvs_dir() -> Path:
    return _base() / "venvs"


def cookies_dir() -> Path:
    """Netscape cookie jars exported from the user's real browser.

    One file per domain (``<domain>.cookies.txt``). Written by
    ``POST /cookies/import``, read by loom's ``FilesystemCookieStore`` (the
    web-scrape tool) and by ``browser.cookies`` when sharing a login with a
    bot's managed Chrome.
    """
    return _base() / "cookies"


def shared_vault_root() -> Path:
    p = _ROOT / "shared" / "vault"
    p.mkdir(parents=True, exist_ok=True)
    return p
