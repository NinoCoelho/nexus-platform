# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A tool that ``tool_search`` announces must really reach the provider.

Live failure (2026-12-25): in the master chat the advertised set was at the
cap, so ``dashboard_manage`` was "now available" 25 times and never declared.
"""
from __future__ import annotations

import json

import pytest
from loom.tools.registry import ToolRegistry

from platform_core.agent import tool_discovery as td
from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
from platform_core.agent.context import CURRENT_SESSION_ID
from platform_core.agent.llm import ToolSpec

HIDDEN = [f"extra_{i:02d}" for i in range(20)] + ["dashboard_manage"]


@pytest.fixture()
def reg(monkeypatch):
    class _Agent:
        tool_discovery = True
        tool_advertisement = "sticky"
        tool_discovery_sticky_max = 28
        core_tools: list[str] = []

    class _Cfg:
        agent = _Agent()

    class _Svc:
        def is_coordinator(self, sid):
            return sid == "master"

    import platform_core.config_file as config_file
    import platform_core.coordinator as coordinator

    monkeypatch.setattr(config_file, "load_cached", lambda: _Cfg(), raising=False)
    monkeypatch.setattr(coordinator, "get_service", lambda: _Svc())
    for name, value in (("_INSTALLED_REGISTRY", None), ("_STICKY", {}), ("_CORE", td._DEFAULT_CORE),
                        ("_MODE", "sticky"), ("_STICKY_MAX", 28)):
        monkeypatch.setattr(td, name, value)
    r = ToolRegistry()
    for n in sorted((td._DEFAULT_CORE | td._MASTER_TOOLS) - {"tool_search"}) + HIDDEN:
        spec = ToolSpec(name=n, description=f"Tool {n}.", parameters={"type": "object", "properties": {}})
        r.register(_SimpleToolHandler(spec, lambda args, _n=n: f"ran {_n}"))
    token = CURRENT_SESSION_ID.set("master")
    assert td.install_tool_discovery(r) is True
    yield r
    CURRENT_SESSION_ID.reset(token)


def _names(r) -> set[str]:
    return {s.name for s in r.specs()}


def _search(*names: str) -> dict:
    return json.loads(td.handle_tool_search({"names": list(names)}))


def test_announced_tool_is_declared_even_with_a_full_set(reg) -> None:
    for n in HIDDEN:
        assert [t["name"] for t in _search(n)["tools"]] == [n]
        assert n in _names(reg)
    assert _search("dashboard_manage")["already_advertised"] == ["dashboard_manage"]


def test_advertised_set_stays_bounded(reg) -> None:
    base = len(_names(reg))
    for n in HIDDEN:
        _search(n)
    assert len(_names(reg)) == base + td._STICKY_MIN_SLOTS


async def test_tool_in_use_outlives_idle_ones(reg) -> None:
    _search("dashboard_manage")
    for n in HIDDEN[:15]:
        _search(n)
        await reg.dispatch("dashboard_manage", {})
    assert "dashboard_manage" in _names(reg) and "extra_00" not in _names(reg)


def test_batch_over_budget_announces_only_what_fits(reg) -> None:
    out = _search(*HIDDEN)
    announced = {t["name"] for t in out["tools"]}
    assert announced <= _names(reg)
    assert announced | set(out["not_loaded"]) == set(HIDDEN)


def test_restart_reseeds_the_most_recent_tools(reg) -> None:
    from types import SimpleNamespace

    hist = [SimpleNamespace(tool_calls=[SimpleNamespace(name=n)]) for n in HIDDEN]
    td.seed_sticky_from_history("master", hist)
    assert "dashboard_manage" in _names(reg) and "extra_00" not in _names(reg)
    _search("extra_00")
    assert {"dashboard_manage", "extra_00"} <= _names(reg)
