"""Characterization of ``build_tool_registry``: ordered tool names + spec hash.

The snapshot in ``fixtures/registry_snapshot.json`` was captured on the
pre-refactor code; the refactor must keep it byte-identical. Regenerate with
``REGEN_REGISTRY_SNAPSHOT=1`` only when a tool is intentionally added/changed.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from platform_core import config_file
from platform_core import home as home_module
from platform_core import vault
from platform_core.agent._loom_bridge.registry import AgentHandlers, build_tool_registry
from platform_core.skills.registry import SkillRegistry

SNAP = Path(__file__).parent / "fixtures" / "registry_snapshot.json"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "vault").mkdir(parents=True)
    monkeypatch.setattr(home_module, "_ROOT", home)
    monkeypatch.setattr(vault, "_VAULT_ROOT", home / "vault")
    monkeypatch.setattr(config_file, "CONFIG_PATH", home / "config.toml")
    monkeypatch.setattr(config_file, "_cache", None, raising=False)
    return home


def _spec_dict(spec):
    if dataclasses.is_dataclass(spec):
        return dataclasses.asdict(spec)
    return {
        "name": spec.name,
        "description": spec.description,
        "parameters": spec.parameters,
    }


def _digest(reg) -> dict:
    handlers = reg._handlers
    all_specs = [_spec_dict(h.tool) for h in handlers.values()]
    adv = reg.specs()
    blob = lambda x: hashlib.sha256(  # noqa: E731
        json.dumps(x, sort_keys=True, default=str).encode()
    ).hexdigest()
    return {
        "registered": list(handlers.keys()),
        "registered_hash": blob(all_specs),
        "advertised": [s.name for s in adv],
        "advertised_hash": blob([_spec_dict(s) for s in adv]),
    }


def _discovery(env, on: bool):
    (env / "config.toml").write_text(f"[agent]\ntool_discovery = {str(on).lower()}\n")
    monkey_cache = config_file
    monkey_cache._cache = None


def _scenarios(env, monkeypatch, tmp_path):
    import platform_core.tools.acp_call as acp
    import platform_core.tools.agent_delegate as deleg

    sk = SkillRegistry(tmp_path / "skills")
    mk = lambda **kw: build_tool_registry(  # noqa: E731
        skill_registry=sk, handlers=AgentHandlers(), **kw
    )
    out = {}

    _discovery(env, True)
    out["default_discovery_on"] = _digest(mk())
    _discovery(env, False)
    out["default_discovery_off"] = _digest(mk())

    monkeypatch.setattr(deleg, "agent_delegate_is_configured", lambda: True)
    out["delegate"] = _digest(mk())
    monkeypatch.setattr(acp, "acp_is_configured", lambda: True)
    out["delegate_acp"] = _digest(mk())
    _discovery(env, True)
    out["delegate_acp_discovery"] = _digest(mk())

    out["browser_disabled"] = _digest(mk(browser_cfg=SimpleNamespace(enabled=False)))
    out["search_ddgs"] = _digest(
        mk(
            search_cfg=SimpleNamespace(
                enabled=True,
                strategy="concurrent",
                providers=[SimpleNamespace(type="ddgs", timeout=5.0, key_env="")],
            )
        )
    )
    out["search_no_key"] = _digest(
        mk(
            search_cfg=SimpleNamespace(
                enabled=True,
                providers=[SimpleNamespace(type="brave", timeout=5.0, key_env="NOPE_X")],
            )
        )
    )
    out["allowlist"] = _digest(mk(tool_allowlist={"vault_read", "vault_list", "nexus_sessions"}))
    out["allowlist_empty"] = _digest(mk(tool_allowlist=set()))

    from loom.home import AgentHome
    from loom.permissions import AgentPermissions

    h = AgentHome(tmp_path / "agenthome")
    out["profile_tool"] = _digest(mk(home=h, permissions=AgentPermissions()))
    return out


def test_registry_snapshot(env, monkeypatch, tmp_path):
    got = _scenarios(env, monkeypatch, tmp_path)
    if os.environ.get("REGEN_REGISTRY_SNAPSHOT"):
        SNAP.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
    want = json.loads(SNAP.read_text())
    assert got.keys() == want.keys()
    for k in want:
        assert got[k] == want[k], k


def test_registry_set_differences(env, monkeypatch, tmp_path):
    """Sanity: the scenarios actually differ where they should."""
    got = _scenarios(env, monkeypatch, tmp_path)
    reg = lambda k: set(got[k]["registered"])  # noqa: E731
    assert "agent_delegate" in reg("delegate") - reg("default_discovery_off")
    assert "acp_call" in reg("delegate_acp") - reg("delegate")
    assert "browser" not in reg("browser_disabled")
    assert "web_search" in reg("search_ddgs")
    assert len(got["allowlist"]["registered"]) <= 3
