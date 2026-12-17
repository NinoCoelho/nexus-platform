"""Connector catalog: one normalized view of everything a workflow step can call.

Sources: native nodes (static), agent tools, and MCP servers. The editor renders
this catalog; the engine itself never reads it (stages stay ``tool``/``mcp_tool``/...).
Pure functions over plain data so they are testable without an agent or a server.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from .service import DENIED_TOOLS

_OBJ: dict[str, Any] = {"type": "object", "properties": {}}

# Tool-name prefix -> (connector id, display name, icon). Anything else lands in "tools".
_GROUPS: dict[str, tuple[str, str, str]] = {
    "vault": ("vault", "Vault", "folder"),
    "kanban": ("kanban", "Kanban", "kanban"),
    "calendar": ("calendar", "Calendar", "calendar"),
    "memory": ("memory", "Memory", "brain"),
    "http": ("http", "HTTP", "globe"),
    "web": ("web", "Web", "globe"),
    "search": ("web", "Web", "globe"),
    "heartbeat": ("heartbeat", "Heartbeat", "clock"),
    "knowledge": ("knowledge", "Knowledge", "book"),
}
_READONLY = re.compile(r"(^|_)(read|list|get|search|view|query|find|stats|status|describe|fetch)(_|$)")


def _group_of(name: str) -> tuple[str, str, str]:
    head = re.split(r"[_.]", name, maxsplit=1)[0]
    return _GROUPS.get(head, ("tools", "Other tools", "wrench"))


def is_mutating(name: str, args_hint: dict[str, Any] | None = None) -> bool:
    """Conservative: an action is read-only only when its name says so (or MCP says so)."""
    if args_hint and args_hint.get("readOnlyHint") is True:
        return False
    return not _READONLY.search(name)


def _action(aid: str, label: str, desc: str, schema: dict[str, Any], binding: dict[str, Any], out: str, mutating: bool) -> dict[str, Any]:
    return {
        "id": aid, "label": label, "description": (desc or "").strip()[:400], "schema": schema or _OBJ,
        "binding": binding, "output_hint": out, "mutating": mutating,
    }


def builtin_connectors() -> list[dict[str, Any]]:
    """Control-flow nodes that are stage types of their own, not tools."""

    def node(cid: str, name: str, icon: str, aid: str, desc: str, schema: dict[str, Any], stage: str, out: str, mutating: bool = False) -> dict[str, Any]:
        return {
            "id": cid, "name": name, "icon": icon, "category": "native", "kind": "builtin", "auth": "none",
            "actions": [_action(aid, name, desc, schema, {"type": stage}, out, mutating)],
        }

    s = lambda props, req=(): {"type": "object", "properties": props, "required": list(req)}  # noqa: E731
    return [
        node("agent", "Agent", "sparkles", "agent", "Ask the agent to do something and use its answer (optionally choose a branch).",
             s({"goal": {"type": "string", "x-widget": "textarea", "title": "Goal"},
                "choose": {"type": "array", "items": {"type": "string"}, "title": "Branches"},
                "default": {"type": "string", "title": "Default branch"}}, ["goal"]), "agent", "text, choice", True),
        node("gate", "Approval", "shield", "gate", "Pause until a person approves or rejects.",
             s({"prompt": {"type": "string", "x-widget": "textarea", "title": "Question"}}, ["prompt"]), "gate", "approved"),
        node("wait", "Wait", "hourglass", "wait", "Pause for a while before continuing.",
             s({"seconds": {"type": "number", "title": "Seconds", "minimum": 0}}), "wait", "-"),
        node("branch", "Router", "git-branch", "branch", "A decision point: children use a condition to pick their path.",
             s({}), "branch", "-"),
        node("subflow", "Subflow", "workflow", "subflow", "Run another workflow and use its result.",
             s({"workflow": {"type": "string", "x-widget": "workflow", "title": "Workflow"},
                "input": {"type": "object", "title": "Input"}}, ["workflow"]), "subflow", "run_id, outputs", True),
    ]


def tool_connectors(tools: Iterable[tuple[str, str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Agent tools grouped by prefix. Forbidden tools never appear."""
    groups: dict[str, dict[str, Any]] = {}
    for name, desc, params in sorted(tools, key=lambda t: t[0]):
        if name in DENIED_TOOLS or "__" in name:  # "a__b" is an MCP tool, listed under its server
            continue
        cid, cname, icon = _group_of(name)
        g = groups.setdefault(cid, {
            "id": cid, "name": cname, "icon": icon, "category": "tools", "kind": "tool", "auth": "none", "actions": [],
        })
        g["actions"].append(_action(name, name, desc, params, {"type": "tool", "tool": name}, "result", is_mutating(name)))
    return list(groups.values())


def mcp_connectors(handlers: Iterable[Any], servers: dict[str, bool]) -> list[dict[str, Any]]:
    """One connector per MCP server; ``servers`` maps name -> connected (also lists idle ones)."""
    by: dict[str, list[Any]] = {n: [] for n in servers}
    for h in handlers:
        ns = getattr(h, "namespace", None) or str(h.tool.name).split("__", 1)[0]
        by.setdefault(ns, []).append(h)
    out = []
    for ns, hs in sorted(by.items()):
        actions = []
        for h in sorted(hs, key=lambda x: x.tool.name):
            full = str(h.tool.name)
            tool = full.split("__", 1)[1] if full.startswith(f"{ns}__") else full
            ann = getattr(h.tool, "annotations", None) or (getattr(h, "meta", None) or {})
            hint = ann if isinstance(ann, dict) else {}
            actions.append(_action(
                tool, tool, getattr(h.tool, "description", ""), getattr(h.tool, "parameters", None) or _OBJ,
                {"type": "mcp_tool", "server": ns, "tool": tool}, "result", is_mutating(tool, hint),
            ))
        out.append({
            "id": f"mcp:{ns}", "name": ns, "icon": "plug", "category": "mcp", "kind": "mcp",
            "auth": "mcp_server", "connected": bool(servers.get(ns)), "actions": actions,
        })
    return out


def build_catalog(
    tools: Iterable[tuple[str, str, dict[str, Any]]],
    mcp_handlers: Iterable[Any] = (),
    mcp_servers: dict[str, bool] | None = None,
) -> dict[str, Any]:
    return {"connectors": [*builtin_connectors(), *tool_connectors(tools), *mcp_connectors(mcp_handlers, mcp_servers or {})]}
