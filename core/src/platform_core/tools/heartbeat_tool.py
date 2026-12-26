# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""manage_heartbeat agent tool.

Lets the agent create, list, enable, disable, and delete heartbeats.
The manager is resolved lazily via a getter because the heartbeat registry
and store are created inside the lifespan (after the tool registry is built).

Guard rails (do not remove):

- ``create`` writes arbitrary driver Python that runs inside this process, so
  it requires explicit human approval first (same fail-closed gate as
  data-changing REST connections). Refusal, timeout or a missing approval
  channel writes nothing to disk.
- Heartbeats bundled in ``heartbeat_drivers/`` are shared by the whole
  installation and can never be created, deleted, enabled or disabled here.
- Every mutating action validates ``name`` before touching the manager —
  loom's ``delete`` does ``rmtree(heartbeats_dir / name)`` unchecked, so an
  unvalidated ``..`` would erase the platform home.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from ..agent.llm import ToolSpec
from ..heartbeat_drivers import DRIVERS_DIR

# The approval card is a choice prompt; oversized driver code is refused
# instead of truncated — the user must see exactly what will run.
APPROVAL_PROMPT_MAX_CHARS = 6000

HEARTBEAT_MANAGE_TOOL = ToolSpec(
    name="manage_heartbeat",
    description=(
        "Create, delete, enable, disable, or list heartbeats. "
        "A heartbeat is a recurring scheduled task: the driver detects events "
        "and the agent processes them. "
        "Actions: create | delete | enable | disable | list."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "delete", "enable", "disable", "list"],
                "description": "Operation to perform.",
            },
            "name": {
                "type": "string",
                "description": (
                    "Heartbeat identifier (slug: [a-zA-Z0-9_-], max 64 chars). "
                    "Must match the directory name."
                ),
            },
            "description": {
                "type": "string",
                "description": "One-line description of what this heartbeat does.",
            },
            "schedule": {
                "type": "string",
                "description": (
                    "When to run. Accepts cron (e.g. '*/5 * * * *'), "
                    "@daily / @hourly shorthands, or natural language "
                    "('every 5 minutes', 'every hour', 'every 2 days')."
                ),
            },
            "instructions": {
                "type": "string",
                "description": "Markdown instructions for the agent when an event fires.",
            },
            "driver_code": {
                "type": "string",
                "description": (
                    "Python source for driver.py. Must define a class named "
                    "'Driver' that subclasses HeartbeatDriver and implements "
                    "async check(self, state: dict) -> tuple[list[HeartbeatEvent], dict]."
                ),
            },
        },
        "required": ["action"],
    },
)


def _is_bundled(record: Any) -> bool:
    """True when the heartbeat record lives in the bundled ``heartbeat_drivers/`` dir."""
    try:
        Path(str(getattr(record, "source_dir", ""))).resolve().relative_to(
            Path(DRIVERS_DIR).resolve()
        )
        return True
    except (ValueError, OSError):
        return False


def _bundled_conflict(manager: Any, name: str) -> bool:
    """True when ``name`` is a bundled heartbeat (blocks create collisions too)."""
    registry = getattr(manager, "_registry", None)
    if registry is None:
        return False
    try:
        record = registry.get(name)
    except Exception:
        return False
    return record is not None and _is_bundled(record)


def _build_approval_prompt(args: dict[str, Any]) -> str:
    driver_code = str(args.get("driver_code", ""))
    return "\n".join([
        "Approve creating this heartbeat? Its driver runs inside the platform process.",
        "",
        f"Name: {args.get('name', '')}",
        f"Description: {args.get('description', '')}",
        f"Schedule: {args.get('schedule', '')}",
        "",
        f"Instructions for the agent on each event:\n{args.get('instructions') or '(none)'}",
        "",
        "Driver code that will run on every event check:",
        "```python",
        driver_code,
        "```",
    ])


async def handle_heartbeat_manage_tool(
    args: dict[str, Any],
    manager_getter: Callable[[], Any] | None,
) -> str:
    if manager_getter is None:
        return json.dumps({
            "ok": False,
            "error": "manage_heartbeat unavailable: heartbeat system not initialised",
        })
    try:
        manager = manager_getter()
        action = str(args.get("action", ""))
        handlers: dict[str, Callable[[dict], str]] = {
            "create": manager.create,
            "delete": manager.delete,
            "enable": manager.enable,
            "disable": manager.disable,
            "list": manager.list_heartbeats,
        }
        handler = handlers.get(action)
        if handler is None:
            return json.dumps({
                "ok": False,
                "error": (
                    f"unknown action {action!r}; expected one of "
                    "create | delete | enable | disable | list"
                ),
            })

        if action != "list":
            name = str(args.get("name", ""))
            from loom.heartbeat.types import validate_heartbeat_id

            try:
                validate_heartbeat_id(name)
            except ValueError as exc:
                return json.dumps({"ok": False, "error": f"invalid heartbeat name: {exc}"})
            if _bundled_conflict(manager, name):
                return json.dumps({
                    "ok": False,
                    "error": (
                        f"heartbeat {name!r} is bundled with the installation "
                        "and cannot be managed here"
                    ),
                })

        if action == "create":
            missing = [
                field for field in ("name", "description", "schedule", "driver_code")
                if not str(args.get(field, "")).strip()
            ]
            if missing:
                return json.dumps({
                    "ok": False,
                    "error": f"missing required field(s): {', '.join(missing)}",
                })
            from loom.heartbeat.cron import parse_schedule

            try:
                parse_schedule(str(args["schedule"]))
            except ValueError as exc:
                return json.dumps({"ok": False, "error": f"invalid schedule: {exc}"})
            prompt = _build_approval_prompt(args)
            if len(prompt) > APPROVAL_PROMPT_MAX_CHARS:
                return json.dumps({
                    "ok": False,
                    "error": (
                        f"driver_code too large for the approval card "
                        f"(limit {APPROVAL_PROMPT_MAX_CHARS} chars); nothing was created"
                    ),
                })
            from ..connections.openapi_adapter import request_approval

            refusal = await request_approval(prompt)
            if refusal is not None:
                return json.dumps({"ok": False, "error": refusal})

        result = str(handler(args))
        if result.startswith("error:"):
            return json.dumps({"ok": False, "error": result[len("error:"):].strip()})
        return json.dumps({"ok": True, "message": result})
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})
