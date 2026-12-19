# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The managed overlay: connections the gateway admin granted to this worker's user.

The gateway delivers ``{name: {"type": "mcp"|"api", ...}}`` (secrets already
decrypted) in ``NEXUS_PLATFORM_CONNECTIONS`` at spawn and live via
``PUT /internal/connections``. It lives in memory only and is merged *over* the
user's own ``config.toml`` at MCP build time, so a settings ``save()`` can never
wipe or persist it, and a managed name always wins a clash.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

from ..config_schema import McpServerEntry

log = logging.getLogger(__name__)

ENV_VAR = "NEXUS_PLATFORM_CONNECTIONS"
_MCP_FIELDS = set(McpServerEntry.model_fields)

_lock = threading.Lock()
_managed: dict[str, dict[str, Any]] = {}
_loaded = False


def _parse(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, dict) and v.get("type") in ("mcp", "api")}


def _ensure_loaded() -> None:
    global _loaded
    with _lock:
        if _loaded:
            return
        _loaded = True
        text = os.environ.get(ENV_VAR, "")
        if text:
            try:
                _managed.update(_parse(json.loads(text)))
            except ValueError:
                log.warning("connections: %s is not valid JSON; ignored", ENV_VAR)


def set_managed(servers: dict[str, Any]) -> dict[str, list[str]]:
    """Replace the overlay. Returns which names were added / removed / kept."""
    global _loaded
    new = _parse(servers)
    with _lock:
        _loaded = True
        old = set(_managed)
        added = sorted(set(new) - old)
        removed = sorted(old - set(new))
        kept = sorted(old & set(new))
        _managed.clear()
        _managed.update(new)
    return {"added": added, "removed": removed, "kept": kept}


def managed(type_: str | None = None) -> dict[str, dict[str, Any]]:
    _ensure_loaded()
    with _lock:
        return {k: dict(v) for k, v in _managed.items() if type_ in (None, v.get("type"))}


def is_managed(name: str) -> bool:
    _ensure_loaded()
    with _lock:
        return name in _managed


def mcp_entries() -> dict[str, McpServerEntry]:
    """Managed ``type: mcp`` connections as the entries ``build_mcp_manager`` expects."""
    out: dict[str, McpServerEntry] = {}
    for name, cfg in managed("mcp").items():
        try:
            out[name] = McpServerEntry(**{k: v for k, v in cfg.items() if k in _MCP_FIELDS})
        except Exception:  # noqa: BLE001 — one bad connection must not break MCP startup
            log.exception("connections: invalid managed MCP server %r skipped", name)
    return out


def admin_read_only(namespace: str | None, tool: str, meta: dict[str, Any] | None = None) -> bool:
    """Did the *admin* (not the remote server) attest this managed tool is read-only?

    * ``api`` connections: handlers are built by us from the HTTP method, so the
      ``readOnlyHint`` we put in their meta is trustworthy (GET/HEAD only).
    * ``mcp`` connections: only tools listed in the connection's ``read_only_tools``.

    Anything else (a user's own server, an MCP server's self-declared hint) is False.
    """
    if not namespace:
        return False
    cfg = managed().get(namespace)
    if cfg is None:
        return False
    if cfg.get("type") == "api":
        return bool(meta and meta.get("nexus_api") and meta.get("readOnlyHint") is True)
    return tool in (cfg.get("read_only_tools") or [])
