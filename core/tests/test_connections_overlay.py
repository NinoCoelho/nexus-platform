# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Managed connections overlay: merged over config.toml, memory-only, wins clashes."""

from __future__ import annotations

import pytest

from platform_core.config_file import NexusConfig
from platform_core.config_schema import McpServerEntry
from platform_core.connections import overlay
from platform_core.mcp_lifecycle import build_mcp_manager


@pytest.fixture(autouse=True)
def _clean():
    overlay.set_managed({})
    yield
    overlay.set_managed({})


def _cfg(**servers) -> NexusConfig:
    cfg = NexusConfig()
    cfg.mcp.servers.update({k: McpServerEntry(**v) for k, v in servers.items()})
    return cfg


def test_overlay_only_builds_manager():
    overlay.set_managed({"gh": {"type": "mcp", "transport": "streamable-http", "url": "https://x/mcp",
                                "headers": {"Authorization": "Bearer t"}}})
    mgr = build_mcp_manager(_cfg())
    assert mgr is not None and "gh" in mgr.server_names
    assert overlay.is_managed("gh")


def test_managed_wins_clash_and_user_entries_kept():
    overlay.set_managed({"a": {"type": "mcp", "transport": "streamable-http", "url": "https://managed/mcp"}})
    mgr = build_mcp_manager(_cfg(
        a={"transport": "streamable-http", "url": "https://personal/mcp"},
        b={"transport": "stdio", "command": ["echo"]},
    ))
    assert set(mgr.server_names) == {"a", "b"}
    assert mgr._configs["a"].url == "https://managed/mcp"


def test_api_type_not_an_mcp_entry_and_bad_rows_skipped():
    overlay.set_managed({"petstore": {"type": "api", "base_url": "https://p"},
                         "junk": {"type": "mcp", "transport": "bogus"},
                         "nope": {"type": "other"}})
    assert overlay.mcp_entries() == {}
    assert set(overlay.managed()) == {"petstore", "junk"}
    mgr = build_mcp_manager(_cfg())  # the api entry alone is enough for a manager; the bad MCP row is skipped
    assert mgr is not None and mgr.server_names == ["petstore"]


def test_set_managed_reports_diff():
    overlay.set_managed({"a": {"type": "mcp"}, "b": {"type": "mcp"}})
    diff = overlay.set_managed({"b": {"type": "mcp"}, "c": {"type": "mcp"}})
    assert diff == {"added": ["c"], "removed": ["a"], "kept": ["b"]}


async def test_clients_enter_and_exit_in_one_long_lived_task(monkeypatch):
    """anyio cancel scopes die with the task that entered them: connect/reconnect/close must all
    run in the manager's owner task, never in the (short-lived) caller's task."""
    import asyncio

    from platform_core import mcp_lifecycle as ml

    tasks: dict[str, set] = {"enter": set(), "exit": set()}

    class FakeClient:
        def __init__(self, cfg):
            self.cfg = cfg

        async def __aenter__(self):
            tasks["enter"].add(asyncio.current_task())
            return self

        async def __aexit__(self, *a):
            tasks["exit"].add(asyncio.current_task())

    monkeypatch.setattr(ml, "NexusMcpClient", FakeClient)
    cfg = ml.server_config_from_entry("s", McpServerEntry(transport="streamable-http", url="http://x/mcp"))
    mgr = ml.NexusMcpManager([cfg])

    async def start_in_short_task():
        await mgr.__aenter__()

    await asyncio.create_task(start_in_short_task())  # the "request task" ends right here
    assert mgr.is_connected("s")
    await asyncio.create_task(mgr.reconnect("s"))  # another short-lived caller
    await asyncio.create_task(mgr.__aexit__(None, None, None))  # and another for close
    owner_tasks = tasks["enter"] | tasks["exit"]
    assert len(owner_tasks) == 1, "every enter/exit must happen in the one owner task"
    assert not mgr.is_connected("s")
