# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dispatch-time enforcement of the per-turn tool allowlist.

``ALLOWED_TOOLS`` only filters what is *advertised* (``Agent._filtered_tools``);
hidden tools stay dispatchable by design, so a model that guesses a name (or one
found through ``tool_search``) would still run it. Sessions that restrict their
tools for safety (the satellite quick chat) need the refusal to hold at dispatch.
"""

from __future__ import annotations

from loom.tools import ToolRegistry, ToolResult

from .context import ALLOWED_TOOLS

REFUSED = (
    "Tool '{name}' is not available in this conversation. "
    "Use only the tools in your tool list, or answer in text."
)


def install_allowlist_guard(registry: ToolRegistry) -> None:
    wrapped = registry.dispatch

    async def dispatch(name: str, args: dict) -> ToolResult:
        allowed = ALLOWED_TOOLS.get(None)
        if allowed is not None and name not in allowed:
            return ToolResult(text=REFUSED.format(name=name), is_error=True)
        return await wrapped(name, args)

    registry.dispatch = dispatch  # type: ignore[method-assign]
