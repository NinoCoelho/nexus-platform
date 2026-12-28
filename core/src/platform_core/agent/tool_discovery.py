# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Progressive tool discovery — advertise a core set, serve the rest on demand.

Every LLM call re-sends the full tool JSON-schema block; with ~46 tools that
is ~15K tokens per call, of which a typical turn uses three or four. This
module implements the pattern the tool-retrieval literature (RAG-MCP,
ScaleMCP) and production agents converge on:

- A small **core set** is always advertised in the tool block (cheap, cached).
- Everything else stays **dispatchable but hidden**: the registry keeps every
  handler, only ``specs()`` is filtered.
- A single **``tool_search``** tool returns the full schemas of matching
  hidden tools in its *result text* (not by rebuilding the request), so the
  cached prefix survives discovery.

Two advertisement policies (``[agent].tool_advertisement``):

- ``"sticky"`` (default, safe on every provider): once discovered, a tool is
  appended to the advertised set for the rest of the session. Providers that
  constrain generation to declared tool names keep working. Costs ~300
  tokens per discovered tool and one prompt-cache re-write each.
- ``"pure"``: the advertised set never changes after session start. Zero
  overhead and a byte-identical cached prefix, but it relies on the provider
  passing through tool calls to names that were not declared (Anthropic
  does; some OpenAI-compat servers with constrained decoding do not).

Safety properties (inherited from how this registry already works):

- Hidden tools remain fully dispatchable — the skill-name redirect and the
  unknown-tool helper in ``_loom_bridge.registry`` prove undeclared tool
  calls reach handlers here and get handled.
- The coordinator's allowlisted registry never installs discovery (it is
  already minimal and must stay exactly as allowlisted).
"""

from __future__ import annotations

import json
import logging
import re
import threading
from typing import Any

from loom.tools.base import ToolHandler, ToolResult
from loom.types import ToolSpec

from ..agent.context import CURRENT_SESSION_ID

log = logging.getLogger(__name__)


# ── tool_search spec ─────────────────────────────────────────────────────────


TOOL_SEARCH_TOOL = ToolSpec(
    name="tool_search",
    description=(
        "Search Nexus's extended tool catalog. Only core tools are in your "
        "advertised tool list; everything else (kanban, calendar, OCR, "
        "browser, dashboards, HTTP, web search/scrape, MCP tools, …) is "
        "discoverable here. Call with keywords to receive the full JSON "
        "schemas of matching tools, then call them directly by name."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Keywords for what you need (e.g. 'kanban board tasks', 'read a webpage')",
            },
            "names": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Exact tool names to fetch schemas for (skips ranking)",
            },
        },
        "required": [],
    },
)


class _ToolSearchHandler(ToolHandler):
    """Minimal adapter so tool_discovery needs no import from _loom_bridge."""

    def __init__(self) -> None:
        self._spec = TOOL_SEARCH_TOOL

    @property
    def tool(self) -> ToolSpec:
        return self._spec

    async def invoke(self, args: dict) -> ToolResult:
        return ToolResult(text=handle_tool_search(args))


# ── state ────────────────────────────────────────────────────────────────────

# Defaults chosen so a normal turn never needs discovery: I/O primitives,
# skills, sub-agents and the context tools. Everything else (per-domain and
# occasionally-used tools) hides behind tool_search.
_DEFAULT_CORE = frozenset({
    "ask_user", "notify_user", "page", "terminal",
    # How a background run reports back; hidden, small models would only announce it.
    "deliver_message",
    "vault_read", "vault_write", "vault_list", "vault_search",
    # Only route for a file built in the sandbox to reach the vault/user.
    "workspace_transfer",
    # skill_manage is core on purpose: it is the ONLY way to author skills, and
    # when hidden the model announces it but constrained decoding can only emit
    # a declared tool, so it collapsed into repeating skill_view (observed 6x).
    "skills_list", "skill_view", "skill_manage",
    "spawn_subagents",
    # Coordinated @mentions: the owner consults mentioned bots.
    "bot_consult",
    "context_status",
    "history_recall", "tool_search",
    # Machine inventory: the global prompt tells the model to call it before any
    # machine task, so hiding it behind tool_search costs a discovery round-trip
    # (and small models re-search instead of calling it). Inert when unregistered.
    "list_devices",
    # Desktop control (registered only for groups with can_desktop). Hidden behind tool_search
    # the model announced `desktop_observe` but could only emit `terminal` (observed: dozens of
    # trivial shell calls until the loop guard fired) — it must be declared to be callable.
    "desktop_observe", "desktop_act",
    # Phased plan files (Plan/Execute chat modes); must be callable without discovery.
    "plan",
    # Corporate KB (registered by the platform worker only when there is
    # content to consult; filtered out below when absent).
    "kb_search", "kb_read", "kb_propose",
    # External agent delegation (registered only when [delegate] is
    # configured, so these names are inert otherwise).
    "agent_delegate", "delegate_status",
})

# Core tools the HOST registers AFTER ``build_tool_registry`` returns (the worker adds its bridge
# stubs once the core registry — and therefore this install — already ran). Filtering the core by
# "is it in the registry right now" silently dropped them: the model had to ``tool_search`` for
# ``list_devices`` / ``desktop_observe`` and, constrained to declared tools, never called them
# (observed 2026-12-18). Advertising is by handler presence at call time, so listing them here
# is inert when a host never registers them.
_HOST_LATE_CORE = frozenset({"list_devices", "desktop_observe", "desktop_act"})

# Core set for a short-context model (``overflow.PROFILE_MINIMAL``). The full
# core costs ~3.2K tokens of schemas, which on an 8K window is more than the
# budget left for the conversation. Everything dropped here stays registered
# and reachable through ``tool_search`` — this changes what is *advertised*,
# not what is callable. Kept: the vault I/O primitives, skills, the recall tool
# that makes compaction safe, the two HITL channels, terminal, and the
# subagent escape hatch for offloading bulk work out of a small window.
_MINIMAL_CORE = frozenset({
    "ask_user", "notify_user", "deliver_message", "terminal",
    "vault_read", "vault_write", "vault_list", "vault_search",
    "skills_list", "skill_view",
    "spawn_subagents",
    "history_recall", "tool_search",
    "list_devices",
})

# The master chat's job *is* these tools (its prompt tells it to use them), so
# hiding them behind tool_search made it announce them and collapse into
# repeating a core tool (observed: 144x ``notify_user``, never a real call).
# Advertised only to the coordinator session; other sessions keep them hidden.
_MASTER_TOOLS = frozenset({"nexus_sessions", "session_dispatch", "bot_config", "teams"})

_INSTALLED_REGISTRY: Any = None
_MODE: str = "sticky"
_CORE: frozenset[str] = _DEFAULT_CORE
_STICKY_MAX: int = 28
# Slots always left for discovered tools, however large the base set grows. The
# base (core + master tools) had crept up to the cap, so ``tool_search`` said
# "now available" while the tool never reached the provider, and models held to
# declared names re-searched forever (observed 2026-12-25: 25x
# ``tool_search(dashboard_manage)``, never one real call).
_STICKY_MIN_SLOTS = 8
# session_id -> discovered tool names, least recently used first (dict used as
# ordered set). Over budget, the oldest is dropped, never the new one.
_STICKY: dict[str, dict[str, None]] = {}
_STICKY_SESSID_CAP = 64  # bound the map: drop the oldest session's set
_top_k = 4
_lock = threading.Lock()


def _current_session_id() -> str:
    try:
        return CURRENT_SESSION_ID.get() or ""
    except LookupError:
        return ""


def _is_master_session(session_id: str) -> bool:
    if not session_id:
        return False
    try:
        from ..coordinator import get_service

        svc = get_service()
        return svc is not None and svc.is_coordinator(session_id)
    except Exception:  # noqa: BLE001 — never break the tool block over this
        return False


def _core_for_turn() -> frozenset[str]:
    """Core set for this turn, narrowed when the model's window is small.

    Intersected rather than substituted so a user-configured
    ``[agent].core_tools`` still wins: narrowing can only ever remove a name
    the install already advertised, never add one back.
    """
    from .context import CURRENT_CONTEXT_WINDOW, DEGRADED_CONTEXT
    from .loop.overflow import PROFILE_MINIMAL, profile_for_window

    if not DEGRADED_CONTEXT.get(False) and (
        profile_for_window(CURRENT_CONTEXT_WINDOW.get(0)) != PROFILE_MINIMAL
    ):
        return _CORE
    narrowed = _CORE & _MINIMAL_CORE
    # Never advertise nothing: a registry whose core shares no name with the
    # minimal set (an exotic ``core_tools``) keeps its own set.
    return narrowed or _CORE


_SMALL_ALLOWLIST = 12


def _base_names() -> set[str]:
    """Always-advertised names for this turn: core plus the master's own tools."""
    base = set(_core_for_turn())
    if _is_master_session(_current_session_id()):
        handlers = getattr(_INSTALLED_REGISTRY, "_handlers", {}) or {}
        base |= {n for n in _MASTER_TOOLS if n in handlers}
    return base


def _sticky_slots(base: set[str]) -> int:
    """How many discovered tools fit next to ``base``."""
    return max(_STICKY_MIN_SLOTS, _STICKY_MAX - len(base))


def _advertised_names() -> set[str]:
    """Names the LLM sees in the tool block for the current call."""
    from .context import ALLOWED_TOOLS

    restrict = ALLOWED_TOOLS.get(None)
    if restrict is not None and len(restrict) <= _SMALL_ALLOWLIST:
        # A small allowlist (quick chat, wizard) is advertised whole: discovery would only
        # lead the model to search for tools it is not allowed to call.
        handlers = getattr(_INSTALLED_REGISTRY, "_handlers", {}) or {}
        return {n for n in restrict if n in handlers}
    base = _base_names()
    if _MODE != "sticky":
        return base
    disc = [n for n in _STICKY.get(_current_session_id(), ()) if n not in base]
    return base | set(disc[-_sticky_slots(base):])


def _surface_filtered(names: set[str]) -> set[str]:
    """Drop tools that belong to a different chat surface.

    ``page`` only works when the Nexus Chrome side panel hosts the session —
    advertising it on web/iOS turns teaches the model to wonder
    whether "the side panel is open" and narrate fallbacks. ``browser`` (the
    managed CDP Chrome) is refused by the extension gate on panel turns, so
    don't even show it there. Both stay registered and dispatchable (same
    invariant as discovery-hidden tools); the runtime backstops (extension
    gate, page fast-fail) still cover direct or tool_search-discovered calls.
    """
    from .context import TURN_SURFACE, UNATTENDED

    # Only a background run has nobody to reply to; in a conversation the schema would be
    # pure per-call overhead.
    if not UNATTENDED.get():
        names.discard("deliver_message")
    if TURN_SURFACE.get() == "chrome-extension":
        names.discard("browser")
    else:
        names.discard("page")
    return names


def advertised_spec_names() -> set[str]:
    """Public read of the advertised set — core + session-sticky, surface-filtered.

    Pure read: installs nothing and mutates nothing, so callers that run
    before (or without) :func:`install_tool_discovery` — the per-call
    overhead measurement, telemetry — still see the set the provider *would*
    see. Returns an **empty set when progressive disclosure is disabled by
    config**, which callers must treat as "no filtering": the provider really
    does see every schema then. An unreadable config filters to the core set
    (the safe direction — under-counting the overhead costs an early
    compaction, over-counting it refuses every turn).
    """
    try:
        from ..config_file import load_cached

        agent_cfg = getattr(load_cached(), "agent", None)
    except Exception:  # noqa: BLE001 — unreadable config filters to core
        agent_cfg = None
    if agent_cfg is not None and not bool(getattr(agent_cfg, "tool_discovery", False)):
        return set()
    return _surface_filtered(_advertised_names())


def _record_discovery(names: list[str], sid: str | None = None) -> None:
    """Session-sticky advertisement (no-op in pure mode).

    ``names`` become the most recently used; the oldest ones make room.
    """
    if _MODE != "sticky" or not names:
        return
    sid = sid or _current_session_id()
    if not sid:
        return
    with _lock:
        if len(_STICKY) >= _STICKY_SESSID_CAP and sid not in _STICKY:
            _STICKY.pop(next(iter(_STICKY)))
        disc = _STICKY.setdefault(sid, {})
        for name in names:
            disc.pop(name, None)
            disc[name] = None
        slots = _sticky_slots(_base_names())
        while len(disc) > slots:
            oldest = next(iter(disc))
            del disc[oldest]
            log.info("tool discovery: %s dropped from the advertised set (%d slots)", oldest, slots)


def _touch_sticky(name: str) -> None:
    """A discovered tool was called: keep it ahead of the idle ones."""
    with _lock:
        disc = _STICKY.get(_current_session_id())
        if disc and name in disc:
            del disc[name]
            disc[name] = None


def seed_sticky_from_history(session_id: str, history: list[Any]) -> list[str]:
    """Re-advertise the hidden tools this session's history already called.

    ``_STICKY`` lives in worker memory, so a restart (restart button, idle
    eviction, gateway restart) empties it while the transcript still shows the
    model calling ``http_call``/``vault_csv``/``skill_manage``. The model
    imitates its history and emits a tool whose schema is absent from this
    call; providers that constrain generation to declared tools cannot emit it
    and the model collapses into repeating a core tool (observed: 65x
    ``vault_read`` while "announcing" a hidden ``vault_csv``). A tool the
    session has used is, by definition, one it still needs.

    Most recent first, bounded by the sticky cap. Returns the names added.
    """
    if _MODE != "sticky" or not session_id or _INSTALLED_REGISTRY is None:
        return []
    handlers = getattr(_INSTALLED_REGISTRY, "_handlers", {}) or {}
    have = _STICKY.get(session_id, {})
    room = _sticky_slots(_base_names()) - len(have)
    if room <= 0:
        return []
    picked: list[str] = []
    for msg in reversed(history or []):
        for tc in reversed(list(getattr(msg, "tool_calls", None) or [])):
            name = getattr(tc, "name", None)
            # tool_search(names=[...]) discovered those tools even if the model
            # never got to call them (the announce-then-loop case).
            names = [name]
            if name == "tool_search":
                args = getattr(tc, "arguments", None)
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = None
                found = (args or {}).get("names") if isinstance(args, dict) else None
                names = [n for n in (found or []) if isinstance(n, str)]
            for name in names:
                if (name and name in handlers and name not in _CORE
                        and name not in have and name not in picked):
                    picked.append(name)
                    if len(picked) >= room:
                        break
            if len(picked) >= room:
                break
        if len(picked) >= room:
            break
    if picked:
        # ``picked`` is newest first; the last one recorded is the last to go.
        _record_discovery(picked[::-1], session_id)
        log.info("tool discovery: re-advertised %d tools from history: %s", len(picked), picked)
    return picked


# ── ranking ──────────────────────────────────────────────────────────────────


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _rank_hidden(hidden: dict[str, Any], query: str) -> list[tuple[int, str]]:
    """Keyword score hidden tools against ``query``; best first."""
    terms = _tokenize(query)
    if not terms:
        return []
    scored: list[tuple[int, str]] = []
    for name, handler in hidden.items():
        spec = handler.tool
        text = f"{name} {getattr(spec, 'description', '') or ''}".lower()
        hay = set(_tokenize(text))
        name_tokens = set(_tokenize(name))
        score = 0
        for t in terms:
            if t in name_tokens:
                score += 5
            elif t in hay:
                score += 2
            elif any(tok.startswith(t) for tok in name_tokens if len(tok) > len(t)):
                score += 1
        if score > 0:
            scored.append((score, name))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return scored


def _spec_json(handler: Any) -> dict:
    spec = handler.tool
    return {
        "name": spec.name,
        "description": getattr(spec, "description", "") or "",
        "parameters": getattr(spec, "parameters", {}) or {},
    }


def _blurb(description: str, limit: int = 100) -> str:
    text = " ".join((description or "").split())
    if len(text) <= limit:
        return text
    cut = text.rfind(". ", 0, limit + 1)
    if cut >= limit // 3:
        return text[: cut + 1]
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:—-") + "…"


# ── handler ──────────────────────────────────────────────────────────────────


def handle_tool_search(args: dict[str, Any]) -> str:
    reg = _INSTALLED_REGISTRY
    if reg is None:
        return json.dumps({"ok": False, "error": "tool_search not installed"}, ensure_ascii=False)
    advertised = _surface_filtered(_advertised_names())
    handlers = getattr(reg, "_handlers", {}) or {}
    hidden = {n: h for n, h in handlers.items() if n not in advertised}
    wanted = [str(n) for n in (args.get("names") or [])]
    query = str(args.get("query") or "").strip()
    selected: dict[str, Any] = {}
    already_advertised: list[str] = []
    unknown: list[str] = []
    for n in wanted:
        if n in handlers and n not in advertised:
            selected[n] = handlers[n]
        elif n in advertised:
            already_advertised.append(n)
        else:
            unknown.append(n)
    if not hidden:
        out_none: dict[str, Any] = {"ok": True, "tools": [], "note": "No hidden tools — everything is already advertised."}
        if already_advertised:
            out_none["already_advertised"] = already_advertised
        return json.dumps(out_none, ensure_ascii=False)
    if wanted and not selected and not query:
        # Every requested name is either already callable or doesn't exist.
        # Answer that plainly: falling through to the hidden-tool directory
        # (where advertised names never appear) read as "not found", and the
        # model kept searching until it ran out of turn steps.
        out_names: dict[str, Any] = {"ok": bool(already_advertised), "tools": []}
        if already_advertised:
            out_names["already_advertised"] = already_advertised
            out_names["note"] = (
                "These tools are already in your tool list — call them directly "
                "by name. Don't search for them again."
            )
        if unknown:
            out_names["unknown"] = unknown
            out_names["hint"] = "Unknown tool names. Call tool_search with no arguments for the directory."
        return json.dumps(out_names, ensure_ascii=False)
    if not selected and query:
        for _, name in _rank_hidden(hidden, query)[:_top_k]:
            selected[name] = hidden[name]
        if not selected:
            # Nothing hidden matches, but the tool the model wants may already
            # be callable: say so instead of "no hidden tool matches", which
            # reads as "does not exist" and sends it to the vault/shell.
            live = {n: h for n, h in handlers.items() if n in advertised and n != "tool_search"}
            hits = [n for _, n in _rank_hidden(live, query)[:_top_k]]
            if hits:
                return json.dumps({
                    "ok": True,
                    "tools": [],
                    "already_advertised": hits,
                    "note": (
                        "These tools are already in your tool list — call them "
                        "directly by name. Don't search for them again."
                    ),
                }, ensure_ascii=False)
    if not selected and not query:
        # Bare call → compact directory of hidden tools (no schemas).
        catalog = [
            {"name": n, "blurb": _blurb(getattr(hidden[n].tool, "description", "") or "")}
            for n in sorted(hidden)
        ]
        return json.dumps({
            "ok": True,
            "directory": catalog,
            "note": "Hidden tool names+blurbs. Call again with query= or names= to receive full schemas.",
        }, ensure_ascii=False)
    if not selected:
        return json.dumps({
            "ok": False,
            "error": f"no hidden tool matches {query!r}",
            "hint": "Try different keywords, or call with no arguments for the full directory.",
        }, ensure_ascii=False)

    # Never announce more tools than fit: the rest would be schema text only.
    not_loaded: list[str] = []
    if _MODE == "sticky":
        slots = _sticky_slots(_base_names())
        not_loaded = list(selected)[slots:]
        selected = dict(list(selected.items())[:slots])
    discovered = sorted(selected)
    _record_discovery(discovered)
    if _MODE == "sticky":
        note = (
            "These tools were outside your advertised list; they are now "
            "available for the rest of this session. Call them directly by name."
        )
    else:
        note = (
            "These tools are NOT in your advertised tool list, but Nexus will "
            "accept calls to them. Call directly by name using these schemas."
        )
    out: dict[str, Any] = {
        "ok": True,
        "mode": _MODE,
        "tools": [_spec_json(selected[n]) for n in discovered],
        "note": note,
    }
    if not_loaded:
        out["not_loaded"] = not_loaded
        out["note"] += " Those in not_loaded did not fit: search for them when you need them."
    if already_advertised:
        out["already_advertised"] = already_advertised
    if unknown:
        out["unknown"] = unknown
    return json.dumps(out, ensure_ascii=False)


# ── prompt catalog ───────────────────────────────────────────────────────────


def catalog_markdown() -> str:
    """Stable-zone prompt section listing every non-core tool.

    Lists *all* non-core tools regardless of stickiness, so the section only
    changes when the registry itself changes (MCP connect/disconnect — which
    already invalidates the measured overhead). Returns "" when discovery is
    off or there is nothing to list.
    """
    reg = _INSTALLED_REGISTRY
    if reg is None:
        return ""
    handlers = getattr(reg, "_handlers", {}) or {}
    hidden = sorted(n for n in handlers if n not in _CORE and n != "tool_search")
    if not hidden:
        return ""
    lines = [
        "## More tools (on demand)",
        "",
        ("Only your core tools are in the tool schema block above. Everything "
         "below is still callable: call `tool_search(query=\"...\")` (or "
         "`tool_search(names=[\"...\"])`) to receive its full schema, then call "
         "the tool by name."),
        "",
    ]
    for n in hidden:
        spec = handlers[n].tool
        lines.append(f"- `{n}` — {_blurb(getattr(spec, 'description', '') or '')}")
    return "\n".join(lines)


def discovery_stats() -> dict[str, Any]:
    """Counters for /context-stats and logging (Phase 5 telemetry)."""
    reg = _INSTALLED_REGISTRY
    handlers = getattr(reg, "_handlers", {}) or {} if reg else {}
    return {
        "installed": _INSTALLED_REGISTRY is not None,
        "mode": _MODE,
        "core_count": len(_CORE),
        "hidden_count": max(0, len(handlers) - len(_advertised_names())) if reg else 0,
        "sticky_sessions": len(_STICKY),
        "sticky_tools_current_session": len(_STICKY.get(_current_session_id(), {})),
    }


# ── install ──────────────────────────────────────────────────────────────────


def install_tool_discovery(registry: Any) -> bool:
    """Filter ``registry.specs()`` to the advertised set and register ``tool_search``.

    Called from ``build_tool_registry`` after every handler is registered and
    (for restricted registries) after the allowlist applied. Returns True when
    installed; False when disabled by config or not applicable.

    The patch follows the same monkey-patch style the registry already uses
    for ``dispatch``: loom calls ``specs()`` live on every request
    (``loom/loop/_executor.py``), so filtering here controls exactly what the
    provider sees per call — and the overhead measurement in ``_builder``
    automatically measures the advertised set, not the full registry.
    """
    global _INSTALLED_REGISTRY, _MODE, _CORE, _STICKY_MAX

    try:
        from ..config_file import load_cached

        agent_cfg = getattr(load_cached(), "agent", None)
    except Exception:  # noqa: BLE001 — config read failure = disabled
        log.debug("tool discovery: config unreadable; not installing", exc_info=True)
        return False
    if not agent_cfg or not bool(getattr(agent_cfg, "tool_discovery", False)):
        return False

    mode = str(getattr(agent_cfg, "tool_advertisement", "sticky") or "sticky")
    if mode not in ("sticky", "pure"):
        mode = "sticky"
    if mode == "pure":
        # Visibility, not a blocker: pure mode bets on pass-through of
        # undeclared tool calls, which Anthropic does and some
        # OpenAI-compat servers with constrained decoding do not.
        log.warning(
            "tool discovery: pure advertisement mode enabled — discovered tool "
            "schemas are only delivered via tool_search results. If your provider "
            "constrains generation to declared tools, use tool_advertisement='sticky'."
        )

    # Core override: exact names must exist in the registry, else warn+drop
    # (mirrors _apply_tool_allowlist's behavior for unknown names).
    override = [str(n) for n in (getattr(agent_cfg, "core_tools", None) or [])]
    if override:
        handlers = getattr(registry, "_handlers", {}) or {}
        valid = [n for n in override if n in handlers]
        missing = sorted(set(override) - set(valid))
        if missing:
            log.warning("tool discovery: core_tools lists unknown tools, dropped: %s", missing)
        valid.append("tool_search")
        _CORE = frozenset(valid)
    else:
        # Keep defaults that actually exist (conditional tools may be absent).
        _present = getattr(registry, "_handlers", {}) or {}
        _CORE = frozenset(n for n in _DEFAULT_CORE if n in _present or n in _HOST_LATE_CORE) | {"tool_search"}

    try:
        _STICKY_MAX = max(16, int(getattr(agent_cfg, "tool_discovery_sticky_max", 28) or 28))
    except (TypeError, ValueError):
        _STICKY_MAX = 28

    _INSTALLED_REGISTRY = registry
    _MODE = mode
    registry.register(_ToolSearchHandler())

    def _patched_specs() -> list[Any]:
        allowed = _surface_filtered(_advertised_names())
        return [h.tool for name, h in registry._handlers.items() if name in allowed]

    wrapped_dispatch = registry.dispatch

    async def _patched_dispatch(name: str, args: dict) -> ToolResult:
        _touch_sticky(name)
        return await wrapped_dispatch(name, args)

    try:
        registry.specs = _patched_specs  # type: ignore[method-assign]
        registry.dispatch = _patched_dispatch  # type: ignore[method-assign]
    except Exception:  # noqa: BLE001 — never leave the registry unusable
        log.warning("tool discovery: could not patch specs(); not installing", exc_info=True)
        registry.unregister("tool_search")
        _INSTALLED_REGISTRY = None
        return False

    advertised_n = len(_advertised_names())
    log.info(
        "tool discovery installed: %d core + %d hidden tools, mode=%s, sticky_max=%d",
        advertised_n, len(registry._handlers) - advertised_n, mode, _STICKY_MAX,
    )
    return True
