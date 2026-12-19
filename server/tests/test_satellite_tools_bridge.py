# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Satellite endpoints on the server: `filesystem`/`terminal_job` in bridge_tools.

- a plan without a satellite does not expose `filesystem` (and `terminal_job` only with a sandbox);
- the unavailability reason names the tools (§14.1);
- filesystem/terminal_job reads are not "mutable" (pending queue);
- spawn_env rewrites NEXUS_PLATFORM_BRIDGE_TOOLS according to the plan.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from nexus_platform_server import spawn_env
from nexus_platform_server.capabilities import (
    bridge_tools_for_plan,
    capability_env,
)
from nexus_platform_server.relay import tool_mutable

TOOLS = ["terminal", "terminal_job", "filesystem"]


def _plan(flags: dict | None) -> dict:
    return {"id": "p", "flags_json": json.dumps(flags or {})}


def test_plan_with_satellite_keeps_all_tools() -> None:
    assert bridge_tools_for_plan(TOOLS, _plan({}), sandbox_jobs=False) == TOOLS
    assert bridge_tools_for_plan(TOOLS, None, sandbox_jobs=False) == TOOLS


def test_plan_without_satellite_drops_filesystem_and_unsandboxed_jobs() -> None:
    plan = _plan({"can_satellite": False})
    assert bridge_tools_for_plan(TOOLS, plan, sandbox_jobs=False) == ["terminal"]
    assert bridge_tools_for_plan(TOOLS, plan, sandbox_jobs=True) == ["terminal", "terminal_job"]


@pytest.mark.parametrize(
    ("flags", "connected", "bridge", "fragment"),
    [
        ({"can_satellite": False}, True, True, "not enabled on this plan"),
        ({}, True, False, "disabled on this server"),
        ({}, False, True, "no computer of yours is connected"),
    ],
)
def test_unavailable_reason_names_the_tools(flags, connected, bridge, fragment) -> None:
    env = capability_env(_plan(flags), satellite_connected=connected, bridge_enabled=bridge)
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == ""
    reason = json.loads(env["NEXUS_PLATFORM_CAPABILITY_REASONS"])["satellite"]
    assert fragment in reason and "filesystem" in reason and "terminal_job" in reason


def test_mutability_per_action() -> None:
    assert tool_mutable("filesystem", {"action": "read"}) is False
    assert tool_mutable("filesystem", {"action": "list"}) is False
    assert tool_mutable("filesystem", {"action": "stat"}) is False
    assert tool_mutable("filesystem", {"action": "write"}) is True
    assert tool_mutable("filesystem", {}) is True
    assert tool_mutable("terminal_job", {"action": "logs"}) is False
    assert tool_mutable("terminal_job", {"action": "start"}) is True
    assert tool_mutable("terminal", {"action": "read"}) is True  # tool without read-only actions
    assert tool_mutable("page", {}) is False


class _Store:
    def __init__(self, plan: dict | None) -> None:
        self._plan = plan

    def get_plan(self, _pid: str):
        return self._plan

    def disabled_skills(self, _uid: str):
        return set()


def _env_for(tmp_path: Path, plan: dict | None, tools: list[str]) -> dict[str, str]:
    config = SimpleNamespace(bridge_tools=tools, terminal_enabled=False)
    env: dict[str, str] = {"NEXUS_PLATFORM_BRIDGE_TOOLS": ",".join(tools)}
    spawn_env._apply_capabilities(
        env, config, _Store(plan), "u", {"plan_id": "p", "home_path": str(tmp_path)}, lambda _u: True
    )
    return env


def test_spawn_env_filters_bridge_tools_by_plan(tmp_path: Path) -> None:
    env = _env_for(tmp_path, _plan({}), TOOLS)
    assert env["NEXUS_PLATFORM_BRIDGE_TOOLS"] == "terminal,terminal_job,filesystem"
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == "satellite"

    env = _env_for(tmp_path, _plan({"can_satellite": False}), TOOLS)
    assert env["NEXUS_PLATFORM_BRIDGE_TOOLS"] == "terminal"
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == ""


# ── worker: filesystem / terminal_job stubs ────────────────────────────


def _registry(tmp_path: Path):
    from platform_core.agent._loom_bridge.registry import AgentHandlers, build_tool_registry
    from platform_core.skills.registry import SkillRegistry

    return build_tool_registry(
        skill_registry=SkillRegistry(tmp_path / "skills"), handlers=AgentHandlers()
    )


async def test_worker_filesystem_stub_dispatches_to_gateway(tmp_path: Path, monkeypatch) -> None:
    import httpx

    from nexus_platform_worker.local_tools import (
        register_filesystem_tool,
        register_terminal_job_tool,
    )

    registry = _registry(tmp_path)
    assert not registry.has("filesystem")  # the core doesn't have it: physical absence by default
    assert register_filesystem_tool(registry, gateway_url="http://gw", instance_token="tok")
    assert not register_filesystem_tool(registry, gateway_url="http://gw", instance_token="tok")
    assert not register_filesystem_tool(_registry(tmp_path), gateway_url="", instance_token="t")
    assert register_terminal_job_tool(registry, gateway_url="http://gw", instance_token="tok")

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"url": str(request.url), "auth": request.headers["authorization"],
                     "body": json.loads(request.content)})
        return httpx.Response(200, json={"ok": True, "result": {"entries": []}})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient",
        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}),
    )
    res = await registry.dispatch("filesystem", {"action": "list", "path": "~/proj"})
    assert seen[0]["url"] == "http://gw/internal/bridge/dispatch"
    assert seen[0]["auth"] == "Bearer tok"
    assert seen[0]["body"]["tool"] == "filesystem"
    assert seen[0]["body"]["args"] == {"action": "list", "path": "~/proj"}
    assert "entries" in getattr(res, "text", str(res))


def test_desktop_tools_are_opt_in_per_group() -> None:
    tools = [*TOOLS, "desktop_observe", "desktop_act"]
    # default: off (not even the stub is exposed to the agent)
    assert bridge_tools_for_plan(tools, _plan({}), sandbox_jobs=False) == TOOLS
    assert bridge_tools_for_plan(tools, None, sandbox_jobs=False) == TOOLS
    assert bridge_tools_for_plan(tools, _plan({"can_desktop": False}), sandbox_jobs=False) == TOOLS
    # allowed by the admin
    assert bridge_tools_for_plan(tools, _plan({"can_desktop": True}), sandbox_jobs=False) == tools
    # without a satellite in the plan, desktop disappears even with can_desktop
    off = bridge_tools_for_plan(tools, _plan({"can_desktop": True, "can_satellite": False}), sandbox_jobs=False)
    assert "desktop_act" not in off and "desktop_observe" not in off


def test_desktop_tools_count_as_mutable() -> None:
    assert tool_mutable("desktop_observe", {}) is True
    assert tool_mutable("desktop_act", {"action": "click"}) is True


def test_sanitize_bot_limits_and_drops_garbage() -> None:
    from nexus_platform_server.capabilities import sanitize_bot

    assert sanitize_bot(None) is None
    assert sanitize_bot({"name": "x"}) is None  # no id
    bot = sanitize_bot({"id": "b1", "name": "Max\x00<script>" + "x" * 80, "color": "#12AB3f"})
    assert bot and bot["id"] == "b1" and len(bot["name"]) <= 24 and "\x00" not in bot["name"]
    assert bot["color"] == "#12AB3f"
    assert sanitize_bot({"id": "b1", "color": "red"})["color"] == ""
