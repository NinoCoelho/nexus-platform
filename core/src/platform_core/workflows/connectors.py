# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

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
    "dashboard": ("dashboard", "Dashboards", "monitor"),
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
                "default": {"type": "string", "title": "Default branch"},
                "bot": {"type": "string", "x-widget": "bot", "title": "Bot"},
                "model": {"type": "string", "x-widget": "model", "title": "Model"},
                "reasoning": {"type": "string", "x-widget": "reasoning", "enum": ["auto", "off", "low", "medium", "high", "max"], "title": "Reasoning"},
                "fail_prefix": {"type": "string", "title": "Fail when the answer starts with"}},
               ["goal"]), "agent", "text, choice, session_id, bot", True),
        node("gate", "Approval", "shield", "gate", "Pause until a person approves or rejects.",
             s({"prompt": {"type": "string", "x-widget": "textarea", "title": "Question"}}, ["prompt"]), "gate", "approved"),
        node("wait", "Wait", "hourglass", "wait", "Pause for a while before continuing.",
             s({"seconds": {"type": "number", "title": "Seconds", "minimum": 0}}), "wait", "-"),
        node("branch", "Router", "git-branch", "branch", "A decision point: children use a condition to pick their path.",
             s({}), "branch", "-"),
        node("subflow", "Subflow", "workflow", "subflow", "Run another workflow and use its result.",
             s({"workflow": {"type": "string", "x-widget": "workflow", "title": "Workflow"},
                "input": {"type": "object", "title": "Input"}}, ["workflow"]), "subflow", "run_id, outputs", True),
        node("python", "Python", "code", "python", "Run a Python script in the server sandbox (needs the server terminal for your group and automatic execution). "
             "Read `inputs`, set `result`. Fill either the code or a .py file of the vault.",
             s({"code": {"type": "string", "x-widget": "code", "title": "Code", "default": "result = inputs"},
                "file": {"type": "string", "title": "Vault file (.py)"},
                "input": {"type": "object", "title": "Input"},
                "timeout_seconds": {"type": "integer", "title": "Timeout (seconds)", "minimum": 1}}), "python", "result, stdout", True),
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
            # same attestation plan mode uses: admin-defined connections say what is read-only
            from ..connections.overlay import admin_read_only

            mutating = False if admin_read_only(ns, tool, getattr(h, "meta", None)) else is_mutating(tool, hint)
            actions.append(_action(
                tool, tool, getattr(h.tool, "description", ""), getattr(h.tool, "parameters", None) or _OBJ,
                {"type": "mcp_tool", "server": ns, "tool": tool}, "result", mutating,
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
    return {"connectors": [*builtin_connectors(), *tool_connectors(tools), *mcp_connectors(mcp_handlers, mcp_servers or {})],
            "recommended_mcp": RECOMMENDED_MCP}


# Curated suggestions for the step picker: vendor-run (hosted, OAuth) first, then the
# best-maintained official/community servers (sources: vendor docs + 2026 rankings).
# ``match`` substrings detect an already-configured server (matched against its name).
RECOMMENDED_MCP: list[dict[str, Any]] = [
    {"id": "google-workspace", "name": "Google Workspace", "icon": "mail",
     "description": "Gmail, Drive, Docs, Sheets and Calendar through Google's hosted MCP server (separate from the built-in Google accounts in Settings)",
     "host": "gmailmcp.googleapis.com/mcp/v1", "match": ["google", "gmail", "workspace"]},
    {"id": "slack", "name": "Slack", "icon": "message",
     "description": "Channels, messages, threads and history (Slack's hosted server)",
     "host": "mcp.slack.com/mcp", "match": ["slack"]},
    {"id": "notion", "name": "Notion", "icon": "book",
     "description": "Pages, databases and queries (Notion's hosted server)",
     "host": "mcp.notion.com/mcp", "match": ["notion"]},
    {"id": "linear", "name": "Linear", "icon": "kanban",
     "description": "Issues, projects and documents; hosted, with a read-only variant",
     "host": "mcp.linear.app/mcp", "match": ["linear"]},
    {"id": "atlassian", "name": "Jira & Confluence", "icon": "boxes",
     "description": "Jira, Confluence, Bitbucket and Loom via Atlassian Rovo",
     "host": "mcp.atlassian.com/v2/mcp", "match": ["atlassian", "jira", "confluence", "rovo"]},
    {"id": "stripe", "name": "Stripe", "icon": "credit-card",
     "description": "Payments, customers and invoices — moves money, scope the key",
     "host": "mcp.stripe.com", "match": ["stripe"]},
    {"id": "figma", "name": "Figma", "icon": "frame",
     "description": "Design files and Dev Mode (Figma's hosted server)",
     "host": "mcp.figma.com/mcp", "match": ["figma"]},
    {"id": "canva", "name": "Canva", "icon": "image",
     "description": "Create and edit designs (Canva's hosted server)",
     "host": "api.canva.com/connect/v1/mcp", "match": ["canva"]},
    {"id": "github", "name": "GitHub", "icon": "git-branch",
     "description": "Repos, issues and PRs — fine-grained PAT (minimal scopes) via header auth",
     "host": "github/github-mcp-server", "match": ["github"]},
    {"id": "playwright", "name": "Playwright", "icon": "monitor",
     "description": "Drive a real browser via accessibility snapshots (Microsoft)",
     "host": "microsoft/playwright-mcp", "match": ["playwright"]},
    {"id": "context7", "name": "Context7", "icon": "book",
     "description": "Up-to-date library documentation for agents (Upstash)",
     "host": "upstash/context7", "match": ["context7"]},
    {"id": "firecrawl", "name": "Firecrawl", "icon": "globe",
     "description": "Search and scrape pages as clean, agent-ready content",
     "host": "firecrawl/firecrawl-mcp-server", "match": ["firecrawl"]},
    {"id": "brave-search", "name": "Brave Search", "icon": "search",
     "description": "Web search with a no-card free tier (official server)",
     "host": "modelcontextprotocol/servers · brave-search", "match": ["brave"]},
    {"id": "aws", "name": "AWS", "icon": "cloud",
     "description": "AWS services via the official awslabs server monorepo",
     "host": "awslabs/mcp", "match": ["aws", "amazon"]},
    {"id": "supabase", "name": "Supabase", "icon": "database",
     "description": "Tables, RPC, auth and storage (community, Supabase staff)",
     "host": "supabase-community/supabase-mcp", "match": ["supabase"]},
    {"id": "openrouter", "name": "OpenRouter", "icon": "sparkles",
     "description": "Access 200+ models through one gateway server",
     "host": "heltonteixeira/openrouter-mcp", "match": ["openrouter"]},
    {"id": "postgres", "name": "PostgreSQL", "icon": "database",
     "description": "Inspect and query Postgres, read-only by default (official)",
     "host": "modelcontextprotocol/servers · postgres", "match": ["postgres", "pg-"]},
    {"id": "filesystem", "name": "Filesystem", "icon": "folder",
     "description": "Scoped file access on the server host (official reference)",
     "host": "modelcontextprotocol/servers · filesystem", "match": ["filesystem"]},
    {"id": "memory", "name": "Memory", "icon": "brain",
     "description": "Local-first knowledge graph the agent can remember with (official)",
     "host": "modelcontextprotocol/servers · memory", "match": ["memory"]},
    {"id": "obsidian", "name": "Obsidian", "icon": "file-text",
     "description": "Read and edit an Obsidian vault via the Local REST API plugin",
     "host": "mcp-obsidian (community)", "match": ["obsidian"]},
]


# How "Connect" in Settings > MCP prefills the add dialog. Hosted vendor servers
# use streamable-http (OAuth via dynamic client registration where the vendor
# supports it; Google's hosted endpoint has no DCR, so it stays header-token).
# Entries not listed here have no known endpoint and open an empty dialog.
_RECOMMENDED_CONNECT: dict[str, dict[str, Any]] = {
    "google-workspace": {"transport": "streamable-http", "url": "https://gmailmcp.googleapis.com/mcp/v1", "auth": "none"},
    "slack": {"transport": "streamable-http", "url": "https://mcp.slack.com/mcp", "auth": "oauth"},
    "notion": {"transport": "streamable-http", "url": "https://mcp.notion.com/mcp", "auth": "oauth"},
    "linear": {"transport": "streamable-http", "url": "https://mcp.linear.app/mcp", "auth": "oauth"},
    "atlassian": {"transport": "streamable-http", "url": "https://mcp.atlassian.com/v2/mcp", "auth": "oauth"},
    "stripe": {"transport": "streamable-http", "url": "https://mcp.stripe.com", "auth": "oauth"},
    "figma": {"transport": "streamable-http", "url": "https://mcp.figma.com/mcp", "auth": "oauth"},
    "canva": {"transport": "streamable-http", "url": "https://api.canva.com/connect/v1/mcp", "auth": "oauth"},
    "github": {"transport": "streamable-http", "url": "https://api.githubcopilot.com/mcp/", "auth": "header"},
    "context7": {"transport": "streamable-http", "url": "https://mcp.context7.com/mcp", "auth": "none"},
    "playwright": {"transport": "stdio", "command": ["npx", "-y", "@playwright/mcp@latest"], "auth": "none"},
    "memory": {"transport": "stdio", "command": ["npx", "-y", "@modelcontextprotocol/server-memory"], "auth": "none"},
}
for _rec in RECOMMENDED_MCP:
    _rec.update(_RECOMMENDED_CONNECT.get(_rec["id"], {}))
