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
M365_EVENT = "m365.event"
GOOGLE_EVENT = "google.event"
_CONNECTOR_EVENTS = {"m365": M365_EVENT, "google": GOOGLE_EVENT}  # same payload fields and filters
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
    if trigger.type in _CONNECTOR_EVENTS:
        if kind != _CONNECTOR_EVENTS[trigger.type] or payload.get("event") != cfg.get("event"):
            return False
        if trigger.type == "google" and cfg.get("account") and str(payload.get("account", "")).casefold() != str(cfg["account"]).strip().casefold():
            return False
        # personal and shared mail never cross: both sides empty, or the same mailbox
        if str(payload.get("mailbox") or "").casefold() != str(cfg.get("mailbox") or "").strip().casefold():
            return False
        if payload["event"] == "calendar.upcoming":
            return int(payload.get("minutes_before", -1)) == int(cfg.get("minutes_before", 10))
        if payload["event"] == "teams.message":
            if cfg.get("chat_id"):
                if payload.get("chat_id") != cfg["chat_id"]:
                    return False
            elif (payload.get("team_id"), payload.get("channel_id")) != (cfg.get("team_id"), cfg.get("channel_id")):
                return False
            if payload.get("from_me") and not cfg.get("include_own"):
                return False  # the user's own messages (e.g. the agent posting) never start a workflow
            if cfg.get("from") and not fnmatchcase(str(payload.get("from_name", "")).casefold(),
                                                   str(cfg["from"]).casefold()):
                return False
            return not ("mentions_me" in cfg and bool(payload.get("mentions_me")) != cfg["mentions_me"])
        if payload["event"] == "file.changed":
            if payload.get("drive_id") != cfg.get("drive_id"):
                return False
            if payload.get("by_me") and not cfg.get("include_own"):
                return False  # changes made by the user (or their agent) never start a workflow
            if cfg.get("kind") and payload.get("kind") != cfg["kind"]:
                return False
            if cfg.get("folder"):  # the folder itself and everything below it
                want = str(cfg["folder"]).strip("/ ").casefold()
                if not f"{payload.get('folder') or ''}/".casefold().startswith(f"{want}/"):
                    return False
            return not (cfg.get("name") and not fnmatchcase(str(payload.get("name", "")).casefold(),
                                                            str(cfg["name"]).casefold()))
        if payload["event"] == "mail.sent":
            if cfg.get("to") and not any(fnmatchcase(str(a).casefold(), str(cfg["to"]).casefold())
                                         for a in payload.get("to") or []):
                return False
            if cfg.get("subject") and not fnmatchcase(str(payload.get("subject", "")).casefold(),
                                                       str(cfg["subject"]).casefold()):
                return False
            return not ("has_attachments" in cfg and bool(payload.get("has_attachments")) != cfg["has_attachments"])
        sender = str(payload.get("from_address", "")).casefold()
        if cfg.get("from") and not fnmatchcase(sender, str(cfg["from"]).casefold()):
            return False
        if cfg.get("subject") and not fnmatchcase(str(payload.get("subject", "")).casefold(),
                                                   str(cfg["subject"]).casefold()):
            return False
        if cfg.get("importance") and payload.get("importance") != cfg["importance"]:
            return False
        return not ("has_attachments" in cfg and bool(payload.get("has_attachments")) != cfg["has_attachments"])
    if trigger.type == "flow":
        if kind not in FLOW_EVENTS or payload.get("workflow") != cfg.get("workflow"):
            return False
        on = cfg.get("on")
        return on in (None, "any", kind.split(".", 1)[1])
    return False
