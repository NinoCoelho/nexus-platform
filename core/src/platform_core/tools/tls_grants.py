# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Permanent `insecure_tls` grants, per bot and per host.

The user can answer "always on this bot" in the `http_call` confirmation.
We store (bot, host) — not the whole bot — so that turning off TLS on a site
with an expired certificate does not apply to any other destination. The bot is the
session's project (`project_id`); chats without a project use the ``main`` key.
File: ``insecure_tls_grants.json`` in the user's home; to revoke, delete
the entry (or the file).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from .. import home
from ..agent.context import CURRENT_SESSION_ID

log = logging.getLogger(__name__)
_FILE = "insecure_tls_grants.json"


def _path():
    return home.root() / _FILE


def _load() -> dict[str, list[str]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): [str(h) for h in v] for k, v in data.items() if isinstance(v, list)}


def bot_key() -> str:
    """Key of the current session's bot (`project_id`, or ``main``)."""
    from . import context_tool

    sid, store = CURRENT_SESSION_ID.get(), context_tool._STORE_REF
    if sid and store is not None:
        try:
            session = store.get(sid)
            pid = getattr(session, "project_id", None)
            if pid:
                return str(pid)
        except Exception:  # noqa: BLE001 — no store/session: falls back to main
            log.debug("tls_grants: bot_key fallback to main", exc_info=True)
    return "main"


def is_granted(host: str, key: str | None = None) -> bool:
    return host.lower() in _load().get(key or bot_key(), [])


def grant(host: str, key: str | None = None) -> None:
    key, host = key or bot_key(), host.lower()
    data: dict[str, Any] = _load()
    hosts = data.setdefault(key, [])
    if host not in hosts:
        hosts.append(host)
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
