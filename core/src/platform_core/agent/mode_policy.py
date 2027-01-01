# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Plan-mode tool policy (layer 1 of the plan-mode defense in depth).

One central, reviewable table. In plan mode a (tool, action) pair runs only if
it is explicitly in :data:`READ_ONLY`; everything else is denied: unknown
tools, unknown ``action`` values, a missing ``action`` on a multi-action tool,
and every MCP tool not allowlisted in ``[modes.plan] mcp_read_only``. The
server's own ``readOnlyHint`` is never trusted.

:data:`MUTATING` is the explicit counterpart. It does not drive enforcement
(deny-by-default does); it exists so the completeness test can force every new
tool/action to be classified on purpose, and so generic executors stay pinned.

Tools with no ``action`` parameter use :data:`ANY` as their action set.
Layers 2-4 (completeness test, behavioural canary, vault storage guard) live in
``tests/test_mode_policy.py`` and ``vault.py``.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from typing import Any

from loom.tools import ToolRegistry, ToolResult

from .chat_mode import is_plan_mode
from .context import CURRENT_SESSION_ID

log = logging.getLogger(__name__)

ANY = "*"  # the tool has no ``action`` parameter (or every action is covered)

DENY_MESSAGE = (
    "plan mode: this tool/action is not allowed while planning. "
    "Add it as a step in the plan instead."
)


PLAN_READY_MESSAGE = (
    "Plan mode is read-only and the plan is ready. Tell the user to press "
    "'Execute' on the plan card to run the plan. Execute covers that run only: for "
    "anything else (a quick check, a follow-up) they must turn off the Plan toggle "
    "in the composer. "
    "Do not retry this tool."
)
STOP_MESSAGE = (
    "STOP: plan mode blocks this. End your turn now with a plain text reply; "
    "do not call more tools."
)

# Rejections per session in the current turn; reset at every turn start
# (``reset_turn``, called next to the repeat-guard reset in the agent loop).
_REJECTS: "OrderedDict[str, int]" = OrderedDict()
_REJECTS_CAP = 256


def reset_turn(session_id: str | None) -> None:
    _REJECTS.pop(session_id or "", None)


def _has_active_plan(session_id: str) -> bool:
    if not session_id:
        return False
    try:
        from ..vault_plans.store import active_plan

        return active_plan(session_id) is not None
    except Exception:  # noqa: BLE001 - any failure => the no-plan text
        return False


def _rejection_text() -> str:
    sid = CURRENT_SESSION_ID.get() or ""
    n = _REJECTS.pop(sid, 0) + 1
    _REJECTS[sid] = n
    while len(_REJECTS) > _REJECTS_CAP:
        _REJECTS.popitem(last=False)
    if n >= 2:
        return STOP_MESSAGE
    return PLAN_READY_MESSAGE if _has_active_plan(sid) else DENY_MESSAGE


def _s(*actions: str) -> frozenset[str]:
    return frozenset(actions)


_ANY = _s(ANY)

# Always allowed in plan mode (they are how planning works).
ALWAYS_ALLOWED = frozenset({"ask_user"})

# (tool -> allowed actions). Anything not listed here is denied in plan mode.
READ_ONLY: dict[str, frozenset[str]] = {
    # planning / HITL
    # create/revise/read only (writes only plans/; the vault storage guard enforces it).
    # Progress/approval actions belong to execute mode.
    "plan": _s("create", "revise", "get", "get_active"),
    "ask_user": _ANY,
    # discovery / introspection
    "tool_search": _ANY,
    "context_status": _ANY,
    "skills_list": _ANY,
    "skill_view": _ANY,  # may prompt the user for missing credentials (user-driven form)
    "bots_list": _ANY,
    "delegate_status": _ANY,
    "history_recall": _s("search", "get", "recent", "pinned"),
    "memory_read": _ANY,
    "nexus_kb_search": _ANY,
    "kb_search": _ANY,  # worker-registered (gateway KB)
    "kb_read": _ANY,  # worker-registered (gateway KB)
    "list_devices": _ANY,  # worker-registered; gateway query only
    # vault readers
    "vault_list": _ANY,
    "vault_read": _ANY,
    "vault_search": _ANY,
    "vault_semantic_search": _ANY,
    "vault_tags": _ANY,
    "vault_backlinks": _ANY,
    "vault_csv": _s("schema", "sample", "describe", "query", "analyze", "relationships"),
    # structured-data readers
    "kanban_query": _ANY,
    "kanban_manage": _s("view"),
    "calendar_manage": _s("list_calendars", "view", "list_events"),
    "dashboard_manage": _s("view"),
    "datatable_manage": _s(
        "view", "list_rows", "find_rows", "query", "analyze", "suggest_schema",
        "er_diagram", "list_databases", "related_rows",
    ),
    "ontology_manage": _s("view"),
    "manage_heartbeat": _s("list"),
    "workflow_manage": _s("list", "get", "validate", "status", "runs"),
    "event_queue": _s("list"),
    "dashboard_publish_manage": _s("list", "get", "preview"),
    "bot_config": _s("list", "get"),
    "teams": _s("list"),
    "nexus_sessions": _s("projects", "sessions", "read"),
    "site_credentials": _s("list"),
    # display-only (publish a UI card from existing data)
    "show_kanban": _ANY,
    "show_data_table": _ANY,
    "show_dashboard_widget": _ANY,
    "visualize_table": _ANY,
    # outbound GET-only fetchers
    "web_search": _ANY,
    "web_scrape": _ANY,  # judgment call: GET fetch; keeps a cookie jar outside the vault
    # inspection of the page/browser the user already has open
    "page": _s(
        "read", "transcript", "find_element", "inspect_element", "viewport_info",
        "page_signature", "interactive_map", "screenshot",
    ),
    "browser": _s(
        "read", "dom_text", "info", "screenshot", "find_element", "inspect_element",
        "viewport_info", "page_signature", "interactive_map", "ax_tree",
        "element_screenshot", "list_tabs",
    ),
}

# Explicit mutating record. Generic executors are pinned here and the test
# fails if any of them ever shows up in READ_ONLY.
MUTATING: dict[str, frozenset[str]] = {
    # generic executors (arbitrary side effects)
    "terminal": _ANY,
    "terminal_job": _ANY,  # worker-registered
    "http_call": _ANY,
    "acp_call": _ANY,
    "agent_delegate": _ANY,
    "spawn_subagents": _ANY,  # children are guarded too, but start nothing while planning
    "bot_consult": _ANY,  # runs another bot's turn
    "socket": _ANY,  # worker-registered raw sockets
    "filesystem": _s("read", "write", "list", "stat"),  # worker-registered; device access
    "net_check": _ANY,  # worker-registered active probes
    "sys_check": _ANY,  # worker-registered device command
    "desktop_observe": _ANY,  # worker-registered; screenshots may hold secrets
    "desktop_act": _ANY,  # worker-registered; mouse/keyboard on the user's computer
    "plan": _s("update_step", "advance_phase", "approve_phase", "set_status"),
    # outward-facing / notification
    "notify_user": _ANY,
    "deliver_message": _ANY,
    "session_dispatch": _ANY,
    "dispatch_card": _ANY,
    "workspace_transfer": _ANY,
    "kb_propose": _ANY,  # worker-registered
    # persistent writers
    "memory_write": _ANY,
    "skill_manage": _s("create", "edit", "patch", "delete", "write_file", "remove_file"),
    "edit_profile": _ANY,
    "vault_write": _ANY,
    "ocr_image": _ANY,  # writes a text sidecar next to the image in the vault
    "team_package": _s("export", "import"),
    # multi-action tools: mutating half
    "bot_config": _s("create", "update", "delete"),
    "teams": _s("create", "update"),
    "calendar_manage": _s(
        "create_calendar", "update_calendar", "add_event", "update_event",
        "move_event", "delete_event", "complete_event", "reopen_event",
    ),
    "dashboard_manage": _s(
        "set_operations", "add_operation", "remove_operation", "set_widgets",
        "add_widget", "remove_widget", "add_screen", "remove_screen", "add_flow",
        "remove_flow", "add_link", "remove_link", "set_chat_session", "set_title",
        "delete_database",
    ),
    "datatable_manage": _s(
        "create_table", "add_row", "add_rows", "update_row", "delete_row",
        "set_schema", "set_views", "add_field", "update_field", "remove_field",
        "rename_field", "create_relation", "create_junction", "import_csv",
    ),
    "kanban_manage": _s(
        "create_board", "update_board", "add_card", "move_card", "update_card",
        "delete_card", "add_lane", "update_lane", "move_lane", "delete_lane",
        "comment_card", "complete_card", "reopen_card",
    ),
    "manage_heartbeat": _s("create", "delete", "enable", "disable"),
    "ontology_manage": _s(
        "add_type", "update_type", "remove_type", "add_relation", "update_relation",
        "remove_relation", "set_allow_custom_relations", "propose_from_documents",
    ),
    "site_credentials": _s("save", "fill", "delete"),
    "workflow_manage": _s("save", "delete", "enable", "disable", "run", "resume"),
    "event_queue": _s("retry", "discard"),
    "dashboard_publish_manage": _s(
        "create", "save", "add_widget", "update_widget", "remove_widget", "set_data",
        "import_app_widget", "publish", "unpublish", "set_access", "regenerate_slug", "rename", "set_refresh", "refresh_now",
    ),
    "page": _s(
        "click", "type", "scroll", "navigate", "js", "extract", "save_flow",
        "replay", "flows",
    ),
    "browser": _s(
        "navigate", "click", "tap", "type", "key", "scroll", "js", "wait_for",
        "switch_tab", "load_cookies", "extract", "save_flow", "replay", "flows",
    ),
}


def _mcp_key(handler: Any) -> str | None:
    """``"server:tool"`` for an MCP handler, else None."""
    try:
        from loom.mcp.handler import McpToolHandler
    except Exception:  # noqa: BLE001
        return None
    if isinstance(handler, McpToolHandler):
        return f"{handler.namespace or ''}:{handler.original_name}"
    return None


def _admin_read_only(handler: Any) -> bool:
    """Admin-attested read-only tool of a managed connection (Admin > Connections)."""
    try:
        from ..connections import overlay

        return overlay.admin_read_only(
            getattr(handler, "namespace", None), str(getattr(handler, "original_name", "")),
            getattr(handler, "meta", None),
        )
    except Exception:  # noqa: BLE001 - fail closed
        return False


def _mcp_allowlist() -> frozenset[str]:
    try:
        from .. import config_file

        return frozenset(config_file.load_cached().modes.plan.mcp_read_only)
    except Exception:  # noqa: BLE001 - unreadable config => nothing allowlisted
        return frozenset()


def _action_of(args: Any) -> str | None:
    action = args.get("action") if isinstance(args, dict) else None
    return action if isinstance(action, str) and action else None


def allows(tool: str, args: Any = None, handler: Any = None) -> bool:
    """May ``tool`` run with ``args`` in plan mode? Deny by default."""
    if tool in ALWAYS_ALLOWED:
        return True
    key = _mcp_key(handler)
    if key is not None:
        return key in _mcp_allowlist() or _admin_read_only(handler)
    allowed = READ_ONLY.get(tool)
    if allowed is None:
        return False
    if ANY in allowed:
        return True
    action = _action_of(args)
    return action is not None and action in allowed


def advertisable(tool: str, handler: Any = None) -> bool:
    """Keep a tool in ``specs()`` if at least one of its actions can run."""
    key = _mcp_key(handler)
    if key is not None:
        return key in _mcp_allowlist() or _admin_read_only(handler)
    return tool in ALWAYS_ALLOWED or bool(READ_ONLY.get(tool))


def install_mode_guard(registry: ToolRegistry) -> None:
    """Enforce :func:`allows` on ``registry`` while the chat mode is ``plan``.

    The registry is built once and the mode changes per turn, so the mode is
    read at call time. In auto/execute this is a pure pass-through.
    """
    wrapped_dispatch = registry.dispatch
    wrapped_specs = registry.specs

    async def dispatch(name: str, args: dict) -> ToolResult:
        if is_plan_mode():
            handler = registry._handlers.get(name)
            # An unregistered name cannot execute anything in the inner chain
            # (at most the skill-name -> skill_view redirect), so let it through
            # to keep that recovery path and the normal "Unknown tool" error.
            if handler is not None and not allows(name, args, handler):
                log.info("plan mode: denied %s action=%r", name, _action_of(args))
                return ToolResult(text=_rejection_text(), is_error=True)
        return await wrapped_dispatch(name, args)

    def specs() -> list[Any]:
        out = wrapped_specs()
        if not is_plan_mode():
            return out
        return [
            s for s in out if advertisable(s.name, registry._handlers.get(s.name))
        ]

    registry.dispatch = dispatch  # type: ignore[method-assign]
    registry.specs = specs  # type: ignore[method-assign]


__all__ = [
    "ALWAYS_ALLOWED", "ANY", "DENY_MESSAGE", "PLAN_READY_MESSAGE", "STOP_MESSAGE", "reset_turn", "MUTATING", "READ_ONLY",
    "advertisable", "allows", "install_mode_guard",
]
