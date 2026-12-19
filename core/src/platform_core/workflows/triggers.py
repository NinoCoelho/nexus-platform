# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Event-trigger matching (pure functions; no I/O).

Events come from the outbox as ``(kind, payload)``. Payloads can carry
untrusted text (card titles, note paths); matching only compares them, and
stages see them solely through explicit ``${trigger.event...}`` references.
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any

from .model import Trigger

VAULT_EVENT = "vault.changed"
HOOK_EVENT = "hook.received"
FLOW_EVENTS = ("flow.completed", "flow.failed")


def ignored_vault_path(path: str) -> bool:
    """Paths that must never trigger workflows (definitions, caches, system)."""
    parts = [p for p in path.split("/") if p]
    if not parts:
        return True
    if parts[0] == "workflows":
        return True  # a definition edit is not data; also stops self-edit loops
    return any(p.startswith(".") or p == "_system" for p in parts)


def _lane_matches(want: str, payload: dict[str, Any]) -> bool:
    w = want.strip().casefold()
    return w in {str(payload.get("lane_id", "")).casefold(), str(payload.get("lane_title", "")).casefold()}


def matches(trigger: Trigger, kind: str, payload: dict[str, Any]) -> bool:
    cfg = trigger.config
    if trigger.type == "kanban":
        if not kind.startswith("kanban."):
            return False
        event = kind.split(".", 1)[1]
        if cfg.get("event") and cfg["event"] != event:
            return False
        if cfg.get("board") and not fnmatchcase(str(payload.get("board", "")), str(cfg["board"])):
            return False
        return not (cfg.get("lane") and not _lane_matches(str(cfg["lane"]), payload))
    if trigger.type == "vault":
        return kind == VAULT_EVENT and fnmatchcase(str(payload.get("path", "")), str(cfg.get("path", "")))
    if trigger.type == "hook":
        if kind != HOOK_EVENT or payload.get("hook") != cfg.get("hook"):
            return False
        # `device` pins the hook to one satellite (id or alias-free device id); it separates
        # the owner's devices from each other — it is not a boundary against the owner.
        dev = cfg.get("device")
        return not dev or payload.get("source") == f"satellite:{dev}"
    if trigger.type == "satellite":
        if kind != HOOK_EVENT or payload.get("hook") != f"sensor-{cfg.get('sensor')}":
            return False
        body = payload.get("body")
        state = body.get("state") if isinstance(body, dict) else None
        if cfg.get("state", "fired") not in ("any", state):
            return False
        dev = cfg.get("device")
        return not dev or payload.get("source") == f"satellite:{dev}"
    if trigger.type == "flow":
        if kind not in FLOW_EVENTS or payload.get("workflow") != cfg.get("workflow"):
            return False
        on = cfg.get("on")
        return on in (None, "any", kind.split(".", 1)[1])
    return False
