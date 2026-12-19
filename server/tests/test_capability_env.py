# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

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


# ── estado vivo (§14.1b) — o satélite conecta com o worker rodando ──────────

from nexus_platform_server.relay import RelayHub
from nexus_platform_server.supervisor import capability_state_path, write_capability_state


class _FakeStore:
    """Só o que refresh_capability_state usa — hermético, sem SQLite."""

    def __init__(self, users: dict, plans: dict | None = None) -> None:
        self._users = users
        self._plans = plans or {}

    def get_user(self, user_id: str):
        return self._users.get(user_id)

    def get_plan(self, plan_id: str):
        return self._plans.get(plan_id)

    def disabled_skills(self, user_id: str) -> list[str]:
        return []  # §14.1 overrides — nenhum toggle nestes testes

    def get_global_setting(self, key: str):
        return None  # config global do admin — nenhuma nestes testes


def _supervisor(tmp_path: Path, store, online: dict):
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
    return WorkerSupervisor(config, store, satellite_status=lambda uid: online.get(uid, False))


def test_capability_state_file_roundtrip(tmp_path: Path) -> None:
    env = {
        "NEXUS_PLATFORM_CAPABILITIES": SATELLITE_CAPABILITY,
        "NEXUS_PLATFORM_CAPABILITY_REASONS": "",
    }
    path = write_capability_state(tmp_path / "home" / ".nexus-platform" / "cap.json", env)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"capabilities": [SATELLITE_CAPABILITY], "reasons": {}, "disabled_skills": []}

    off = write_capability_state(
        path,
        {
            "NEXUS_PLATFORM_CAPABILITIES": "",
            "NEXUS_PLATFORM_CAPABILITY_REASONS": json.dumps(
                {SATELLITE_CAPABILITY: "offline"}, ensure_ascii=False
            ),
        },
    )
    data = json.loads(off.read_text(encoding="utf-8"))
    assert data["capabilities"] == []
    assert data["reasons"][SATELLITE_CAPABILITY] == "offline"
    assert data["disabled_skills"] == []


def test_refresh_flips_live_state_without_respawn(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".nexus-platform").mkdir(parents=True)
    online: dict = {"u1": False}
    store = _FakeStore({"u1": {"id": "u1", "home_path": str(home)}})
    sup = _supervisor(tmp_path, store, online)

    state_file = capability_state_path(home)
    sup.refresh_capability_state("u1")
    assert json.loads(state_file.read_text(encoding="utf-8"))["capabilities"] == []

    # O satélite conecta (mesma lambda que o relay alimenta) — o supervisor
    # reescreve o estado e o worker vê na PRÓXIMA leitura, sem respawn.
    online["u1"] = True
    sup.refresh_capability_state("u1")
    assert json.loads(state_file.read_text(encoding="utf-8"))["capabilities"] == [
        SATELLITE_CAPABILITY
    ]


def test_refresh_skips_a_worker_that_never_ran(tmp_path: Path) -> None:
    home = tmp_path / "home"  # sem .nexus-platform ⇒ worker nunca subiu
    store = _FakeStore({"u1": {"id": "u1", "home_path": str(home)}})
    sup = _supervisor(tmp_path, store, {"u1": True})

    sup.refresh_capability_state("u1")  # não pode nem criar o dir nem lançar

    assert not (home / ".nexus-platform" / "capability-state.json").exists()


def test_refresh_never_raises_on_bad_store(tmp_path: Path) -> None:
    class _Broken:
        def get_user(self, user_id):
            raise RuntimeError("db travado")

    sup = _supervisor(tmp_path, _Broken(), {"u1": True})
    sup.refresh_capability_state("u1")  # best-effort: exceção é engolida


def test_relay_connection_listener_fires_on_connect_and_disconnect(tmp_path: Path) -> None:
    hub = RelayHub([], _FakeStore({}))
    seen: list[str] = []
    hub.set_connection_listener(seen.append)

    hub.connect("dev-1", "u1", ws=None)
    hub.disconnect("dev-1", None)

    assert seen == ["u1", "u1"]


def test_relay_listener_failure_never_breaks_the_hub(tmp_path: Path) -> None:
    hub = RelayHub([], _FakeStore({}))

    def _boom(user_id: str) -> None:
        raise RuntimeError("supervisor morto")

    hub.set_connection_listener(_boom)
    hub.connect("dev-1", "u1", ws=None)
    assert hub.user_devices_connected("u1") == ["dev-1"]
