# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""tool_search must say plainly when requested tools are already callable.

Live failure (2026-12-14): the master re-searched tools that were already
advertised; tool_search fell through to the hidden-tool directory (where they
never appear), the model read that as "not found" and looped until the turn's
step limit, never creating the app it had planned.
"""
from __future__ import annotations

import json

import pytest
from loom.tools.registry import ToolRegistry

from platform_core.agent import tool_discovery
from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
from platform_core.agent.context import CURRENT_SESSION_ID
from platform_core.agent.llm import ToolSpec

TOOLS = ("ask_user", "notify_user", "vault_read", "vault_write", "vault_list",
         "kanban_manage", "ocr_image", "datatable_manage")


def _registry() -> ToolRegistry:
    reg = ToolRegistry()
    for n in TOOLS:
        spec = ToolSpec(name=n, description=f"Test tool {n}.", parameters={"type": "object", "properties": {}})
        reg.register(_SimpleToolHandler(spec, lambda args, _n=n: f"ran {_n}"))
    return reg


@pytest.fixture()
def reg(monkeypatch):
    class _Agent:
        tool_discovery = True
        tool_advertisement = "sticky"
        tool_discovery_sticky_max = 28
        core_tools: list[str] = []

    class _Cfg:
        agent = _Agent()

    import platform_core.config_file as config_file
    monkeypatch.setattr(config_file, "load_cached", lambda: _Cfg(), raising=False)
    monkeypatch.setattr(tool_discovery, "_INSTALLED_REGISTRY", None)
    monkeypatch.setattr(tool_discovery, "_STICKY", {})
    monkeypatch.setattr(tool_discovery, "_CORE", tool_discovery._DEFAULT_CORE)
    monkeypatch.setattr(tool_discovery, "_MODE", "sticky")
    token = CURRENT_SESSION_ID.set("sess-1")
    r = _registry()
    assert tool_discovery.install_tool_discovery(r) is True
    yield r
    CURRENT_SESSION_ID.reset(token)


def _search(**args) -> dict:
    return json.loads(tool_discovery.handle_tool_search(args))


def test_already_advertised_names_get_a_plain_answer(reg) -> None:
    first = _search(names=["datatable_manage"])
    assert [t["name"] for t in first["tools"]] == ["datatable_manage"]
    again = _search(names=["datatable_manage", "vault_read"])
    assert "directory" not in again
    assert again["ok"] is True and again["tools"] == []
    assert again["already_advertised"] == ["datatable_manage", "vault_read"]
    assert "call them directly" in again["note"]


def test_unknown_names_are_reported(reg) -> None:
    out = _search(names=["show_data_table"])
    assert "directory" not in out
    assert out["unknown"] == ["show_data_table"] and out["ok"] is False


def test_mixed_names_fetch_new_and_flag_the_rest(reg) -> None:
    out = _search(names=["ocr_image", "vault_read", "nope"])
    assert [t["name"] for t in out["tools"]] == ["ocr_image"]
    assert out["already_advertised"] == ["vault_read"] and out["unknown"] == ["nope"]


def test_bare_call_still_returns_directory(reg) -> None:
    out = _search()
    assert "directory" in out
    assert {d["name"] for d in out["directory"]} >= {"kanban_manage", "ocr_image"}


# ── steps per turn ───────────────────────────────────────────────────────

@pytest.mark.parametrize(("raw", "want"), [({"max_iterations": 16}, 32), ({"max_iterations": 20}, 20), ({}, 32)])
def test_max_iterations_old_default_is_raised(raw: dict, want: int) -> None:
    from platform_core.config_file import _parse
    assert _parse({"agent": raw}).agent.max_iterations == want


def _hist(*names):
    from types import SimpleNamespace

    return [SimpleNamespace(tool_calls=[SimpleNamespace(name=n)]) for n in names]


def test_history_tools_are_readvertised_after_restart(reg) -> None:
    # worker "restarted": nothing discovered, but the history already used hidden tools
    assert "kanban_manage" not in tool_discovery.advertised_spec_names()
    added = tool_discovery.seed_sticky_from_history(
        "sess-1", _hist("vault_read", "kanban_manage", "ocr_image", "inexistente", "kanban_manage"))
    assert sorted(added) == ["kanban_manage", "ocr_image"]  # core/desconhecidas/duplicadas fora
    adv = tool_discovery.advertised_spec_names()
    assert {"kanban_manage", "ocr_image"} <= adv and "datatable_manage" not in adv


def test_seed_is_idempotent_and_respects_cap(reg, monkeypatch) -> None:
    tool_discovery.seed_sticky_from_history("sess-1", _hist("kanban_manage"))
    assert tool_discovery.seed_sticky_from_history("sess-1", _hist("kanban_manage")) == []
    monkeypatch.setattr(tool_discovery, "_STICKY_MAX", len(tool_discovery._CORE) + 1)
    monkeypatch.setattr(tool_discovery, "_STICKY_MIN_SLOTS", 1)
    got = tool_discovery.seed_sticky_from_history("sess-1", _hist("ocr_image", "datatable_manage"))
    assert got == []  # only 1 slot and already taken by kanban_manage


MASTER = ("nexus_sessions", "session_dispatch", "bot_config", "teams")


def _master_registry() -> ToolRegistry:
    reg = ToolRegistry()
    for n in TOOLS + MASTER:
        spec = ToolSpec(name=n, description=f"Test tool {n}.", parameters={"type": "object", "properties": {}})
        reg.register(_SimpleToolHandler(spec, lambda args, _n=n: f"ran {_n}"))
    return reg


def test_master_tools_advertised_only_to_coordinator(reg, monkeypatch) -> None:
    import platform_core.coordinator as coordinator

    class _Svc:
        def is_coordinator(self, sid):
            return sid == "master-sid"

    monkeypatch.setattr(coordinator, "get_service", lambda: _Svc())
    r = _master_registry()
    assert tool_discovery.install_tool_discovery(r) is True
    names = lambda: {s.name for s in r.specs()}  # noqa: E731
    assert not set(MASTER) & names()  # sess-1 is not the master
    CURRENT_SESSION_ID.set("master-sid")
    assert set(MASTER) <= names()


def test_seed_sticky_reads_tool_search_names(reg) -> None:
    from platform_core.agent.llm.types import ChatMessage, Role, ToolCall

    r = _master_registry()
    assert tool_discovery.install_tool_discovery(r) is True
    msg = ChatMessage(
        role=Role.ASSISTANT,
        tool_calls=[ToolCall(id="c1", name="tool_search", arguments={"names": ["bot_config"]})],
    )
    CURRENT_SESSION_ID.set("sess-2")
    assert tool_discovery.seed_sticky_from_history("sess-2", [msg]) == ["bot_config"]
    assert "bot_config" in {s.name for s in r.specs()}


def test_query_matching_an_advertised_tool_says_so(reg) -> None:
    # ``vault_list`` is core (advertised); a keyword query used to answer
    # "no hidden tool matches", which reads as "does not exist".
    out = _search(query="vault list")
    assert out["ok"] is True and "vault_list" in out.get("already_advertised", [])
    assert "directly" in out["note"]


def test_list_devices_is_core_in_both_profiles() -> None:
    assert "list_devices" in tool_discovery._DEFAULT_CORE
    assert "list_devices" in tool_discovery._MINIMAL_CORE
