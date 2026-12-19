# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

from platform_core.agent import tool_discovery as td


def test_desktop_tools_are_always_advertised_when_registered():
    assert {"desktop_observe", "desktop_act"} <= td._DEFAULT_CORE


def test_tools_registered_after_install_are_still_advertised(monkeypatch):
    """The worker registers the stubs after install: they must not fall into tool_search."""
    from loom.tools.registry import ToolRegistry

    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
    from platform_core.agent.llm import ToolSpec

    class _Agent:
        tool_discovery = True
        tool_advertisement = "sticky"
        tool_discovery_sticky_max = 28
        core_tools: list[str] = []

    class _Cfg:
        agent = _Agent()

    import platform_core.config_file as config_file

    monkeypatch.setattr(config_file, "load_cached", lambda: _Cfg(), raising=False)
    monkeypatch.setattr(td, "_INSTALLED_REGISTRY", None)
    monkeypatch.setattr(td, "_STICKY", {})
    monkeypatch.setattr(td, "_CORE", td._DEFAULT_CORE)

    def add(reg, name):
        spec = ToolSpec(name=name, description=name, parameters={"type": "object", "properties": {}})
        reg.register(_SimpleToolHandler(spec, lambda a: "ok"))

    reg = ToolRegistry()
    for n in ("ask_user", "terminal", "vault_read", "net_check"):
        add(reg, n)
    assert td.install_tool_discovery(reg) is True
    for n in ("list_devices", "desktop_observe", "desktop_act", "sys_check"):
        add(reg, n)  # depois do install, como o worker faz
    advertised = {s.name for s in reg.specs()}
    assert {"list_devices", "desktop_observe", "desktop_act"} <= advertised
    assert "sys_check" not in advertised and "net_check" not in advertised  # continuam sob demanda


def test_sweep_removes_old_desktop_screenshots(tmp_path, monkeypatch) -> None:
    import os
    import time

    from platform_core import context_artifacts as ca

    cache = tmp_path / ".tool-cache"
    cache.mkdir()
    shots = tmp_path / ".desktop"
    shots.mkdir()
    old, fresh = shots / "1.jpg", shots / "2.jpg"
    old.write_bytes(b"a")
    fresh.write_bytes(b"b")
    stale = time.time() - 2 * 3600
    os.utime(old, (stale, stale))
    monkeypatch.setattr(ca, "vault_tool_cache", lambda: cache)
    monkeypatch.setattr(ca, "vault_session_memory", lambda: tmp_path / ".session-memory")
    ca.sweep_context_artifacts()
    assert not old.exists() and fresh.exists()
