"""§14.1 — o env de capabilities que o supervisor injeta no worker.

O core nunca sonda o satélite: o gateway declara a disponibilidade (e o motivo
que o agente deve repassar) no spawn. Estes testes fixam os três caminhos do
§14.1 no lado do control plane.
"""

from __future__ import annotations

import json
from pathlib import Path

from nexus_platform_server.config import PlatformConfig
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.supervisor import (
    SATELLITE_CAPABILITY,
    WorkerSupervisor,
    capability_env,
    plan_flags,
)


def _plan(flags: dict | None) -> dict:
    return {"id": "plan-x", "flags_json": json.dumps(flags or {})}


def test_flags_tolerate_missing_and_malformed() -> None:
    assert plan_flags(None) == {}
    assert plan_flags({"flags_json": None}) == {}
    assert plan_flags({"flags_json": "not json"}) == {}
    assert plan_flags(_plan({"can_satellite": False})) == {"can_satellite": False}


def test_entitled_and_connected_offers_the_capability() -> None:
    env = capability_env(_plan({}), satellite_connected=True, bridge_enabled=True)
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == SATELLITE_CAPABILITY
    assert "NEXUS_PLATFORM_CAPABILITY_REASONS" not in env


def test_plan_can_turn_the_capability_off() -> None:
    env = capability_env(
        _plan({"can_satellite": False}), satellite_connected=True, bridge_enabled=True
    )
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == ""
    reason = json.loads(env["NEXUS_PLATFORM_CAPABILITY_REASONS"])[SATELLITE_CAPABILITY]
    assert "plan" in reason
    assert "admin" in reason


def test_entitled_but_offline_offers_setup_not_execution() -> None:
    env = capability_env(_plan({}), satellite_connected=False, bridge_enabled=True)
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == ""
    reason = json.loads(env["NEXUS_PLATFORM_CAPABILITY_REASONS"])[SATELLITE_CAPABILITY]
    assert "connected" in reason


def test_bridge_disabled_means_no_local_execution() -> None:
    env = capability_env(_plan({}), satellite_connected=True, bridge_enabled=False)
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == ""
    reason = json.loads(env["NEXUS_PLATFORM_CAPABILITY_REASONS"])[SATELLITE_CAPABILITY]
    assert "disabled" in reason


def test_capabilities_env_is_always_present(tmp_path: Path) -> None:
    """Ausente nunca acontece no worker: vazio significa 'nenhuma', não 'não digo'."""
    for connected in (True, False):
        env = capability_env(_plan({}), satellite_connected=connected, bridge_enabled=False)
        assert "NEXUS_PLATFORM_CAPABILITIES" in env


def test_supervisor_uses_plan_and_relay_state(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "gateway.sqlite")
    config = PlatformConfig(
        data_dir=tmp_path,
        gateway_base_url="http://127.0.0.1:18999",
        jwt_ttl_minutes=30,
        worker_idle_secs=1800,
        worker_cap=16,
        spawn_timeout_secs=10,
        sweep_secs=30,
        seed_skills=None,
        bridge_tools=["terminal"],
        default_model=None,
        models={},
    )
    sup = WorkerSupervisor(config, store, satellite_status=lambda uid: uid == "u-online")

    env = sup._capability_env("u-online", {"id": "u-online", "plan_id": None})
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == SATELLITE_CAPABILITY

    env = sup._capability_env("u-offline", {"id": "u-offline", "plan_id": None})
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == ""


def test_supervisor_without_relay_never_offers_it(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "gateway.sqlite")
    config = PlatformConfig(
        data_dir=tmp_path,
        gateway_base_url="http://127.0.0.1:18999",
        jwt_ttl_minutes=30,
        worker_idle_secs=1800,
        worker_cap=16,
        spawn_timeout_secs=10,
        sweep_secs=30,
        seed_skills=None,
        bridge_tools=["terminal"],
        default_model=None,
        models={},
    )
    sup = WorkerSupervisor(config, store)
    env = sup._capability_env("u", {"id": "u", "plan_id": None})
    assert env["NEXUS_PLATFORM_CAPABILITIES"] == ""
