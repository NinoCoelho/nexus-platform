# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""§14.1 — per-user skill overrides: API + injection + live state.

The user turns a skill off → it disappears from the worker's catalog (it is not
[unavailable]); master changes anyone's; the change applies live
via capability-state.json (same file as the capabilities) and at spawn via
env NEXUS_SKILLS_DISABLE.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nexus_platform_server.config import PlatformConfig
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.routes_skills import _skill_view, _togglable
from nexus_platform_server.spawn_env import build_worker_env, capability_snapshot

SEED = "deep-research,coding-agents,brainstorm"


class _Store:
    def __init__(self, home: str = "/tmp/does-not-matter") -> None:
        self.grants: list[str] = []
        self.overrides: dict[str, bool] = {}
        self._home = home

    def get_plan(self, plan_id: str):
        return None

    def get_user(self, user_id: str):
        return {"id": user_id, "home_path": self._home}

    def get_global_setting(self, key: str):
        return None

    def granted_skills(self, user_id: str) -> list[str]:
        return list(self.grants)

    def disabled_skills(self, user_id: str) -> list[str]:
        return sorted(k for k, v in self.overrides.items() if not v)

    def skill_overrides(self, user_id: str) -> dict[str, bool]:
        return dict(self.overrides)


def _config(tmp_path: Path) -> PlatformConfig:
    return PlatformConfig(
        data_dir=tmp_path,
        gateway_base_url="http://127.0.0.1:18999",
        jwt_ttl_minutes=30,
        worker_idle_secs=1800,
        worker_cap=16,
        spawn_timeout_secs=10,
        sweep_secs=30,
        seed_skills=SEED,
        bridge_tools=[],
        default_model=None,
        models={},
    )


def test_toggle_universe_is_seed_plus_org_grants(tmp_path: Path) -> None:
    store = _Store()
    config = _config(tmp_path)
    assert _togglable(store, config, "u1") == ["brainstorm", "coding-agents", "deep-research"]
    store.grants = ["editorial-ghostwriter"]
    assert "editorial-ghostwriter" in _togglable(store, config, "u1")


def test_skill_view_defaults_to_enabled(tmp_path: Path) -> None:
    store, config = _Store(), _config(tmp_path)
    view = _skill_view(store, config, "u1")
    assert view["skills"] == [
        {"name": "brainstorm", "enabled": True},
        {"name": "coding-agents", "enabled": True},
        {"name": "deep-research", "enabled": True},
    ]


def test_spawn_env_carries_disabled_skills(tmp_path: Path, monkeypatch) -> None:
    store, config = _Store(), _config(tmp_path)
    store.overrides = {"coding-agents": False, "brainstorm": True}
    monkeypatch.delenv("NEXUS_PLATFORM_CAPABILITY_STATE", raising=False)

    env, disabled = capability_snapshot(config, store, "u1", {"plan_id": None}, None)

    assert disabled == ["coding-agents"]
    assert env["NEXUS_SKILLS_DISABLE"] == "coding-agents"


def test_full_env_has_the_disable_list(tmp_path: Path, monkeypatch) -> None:
    store, config = _Store(), _config(tmp_path)
    store.overrides = {"deep-research": False}
    monkeypatch.delenv("NEXUS_PLATFORM_CAPABILITY_STATE", raising=False)

    env = build_worker_env(
        config,
        store,
        "u1",
        {"id": "u1", "home_path": str(tmp_path / "home")},
        uds_path="/tmp/u.sock",
        token="tok",
        satellite_status=None,
    )
    assert env["NEXUS_SKILLS_DISABLE"] == "deep-research"


def test_worker_env_sends_auto_model(tmp_path: Path, monkeypatch) -> None:
    """The worker never pins the model: it sends "auto" and the gateway routes.

    Pinning the toml default at spawn defeated the router (which only acts without
    model or with "auto") — every worker call was born explicit.
    """
    store, config = _Store(), _config(tmp_path)
    monkeypatch.delenv("NEXUS_PLATFORM_CAPABILITY_STATE", raising=False)

    env = build_worker_env(
        config,
        store,
        "u1",
        {"id": "u1", "home_path": str(tmp_path / "home")},
        uds_path="/tmp/u.sock",
        token="tok",
        satellite_status=None,
    )
    assert env["NEXUS_LLM_MODEL"] == "auto"


def test_capability_state_file_carries_disabled(tmp_path: Path) -> None:
    from nexus_platform_server.supervisor import (
        WorkerSupervisor,
        capability_state_path,
    )

    home = tmp_path / "home"
    (home / ".nexus-platform").mkdir(parents=True)
    store, config = _Store(home=str(home)), _config(tmp_path)
    store.overrides = {"deep-research": False}
    sup = WorkerSupervisor(config, store, satellite_status=lambda uid: False)

    sup.refresh_capability_state("u1")

    data = json.loads(capability_state_path(home).read_text(encoding="utf-8"))
    assert data["disabled_skills"] == ["deep-research"]


def test_state_file_roundtrip_keeps_disabled(tmp_path: Path) -> None:
    from nexus_platform_server.capabilities import write_capability_state
    from platform_core.skills import availability

    path = write_capability_state(
        tmp_path / "state.json",
        {"NEXUS_PLATFORM_CAPABILITIES": "", "NEXUS_PLATFORM_CAPABILITY_REASONS": "{}"},
        disabled_skills=["alpha", "beta"],
    )
    monkey_free = {"NEXUS_PLATFORM_CAPABILITY_STATE": str(path)}
    for key, value in monkey_free.items():
        __import__("os").environ[key] = value
    try:
        availability._state_cache = None
        assert availability.is_disabled("alpha") and not availability.is_disabled("gamma")
    finally:
        del __import__("os").environ["NEXUS_PLATFORM_CAPABILITY_STATE"]
        availability._state_cache = None


def test_store_roundtrip(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "gw.sqlite")
    store.create_user(
        user_id="u-1",
        email="a@b.c",
        password_hash="x",
        role="user",
        plan_id=None,
        home_path=str(tmp_path / "home"),
    )

    store.set_skill_override("u-1", "alpha", False)
    store.set_skill_override("u-1", "beta", True)
    store.set_skill_override("u-1", "alpha", True)  # re-liga

    assert store.disabled_skills("u-1") == []
    assert store.skill_overrides("u-1") == {"alpha": True, "beta": True}

    store.set_skill_override("u-1", "alpha", False)
    assert store.disabled_skills("u-1") == ["alpha"]


def test_merge_catalog_enriches_and_adds_user_skills() -> None:
    from nexus_platform_server.routes_skills import _merge_catalog

    view = {"user_id": "u1", "skills": [{"name": "alpha", "enabled": False}]}
    catalog = [
        {"name": "alpha", "description": "A", "trust": "builtin", "tags": ["x"]},
        {"name": "mine", "description": "M", "trust": "user"},
    ]
    out = _merge_catalog(view, catalog, {"alpha": False})["skills"]
    assert out[0] == {
        "name": "alpha", "enabled": False, "togglable": True,
        "description": "A", "trust": "builtin", "tags": ["x"],
    }
    assert out[1]["name"] == "mine" and out[1]["togglable"] is False and out[1]["enabled"] is True
    # without a catalog (worker down) the gateway's view stays intact
    assert _merge_catalog(view, [], {})["skills"] == [
        {"name": "alpha", "enabled": False, "togglable": True}
    ]
