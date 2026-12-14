"""Grupos (ex-"planos") + limites individuais — backend sem migração de dados.

Grupo = registro `plans` (mesmo plan_id) com vocabulário novo e dois extras:
group_skills (enabled=1 concede além do seed; enabled=0 nega) e user_limits
(ausência = "segue o grupo"; o MAIS RESTRITIVO vence no mensal). O gate de
modelo por grupo vive em flags_json {"models": [...]}. Cobertura: CRUD via
rotas (incl. compat /admin/plans), visibilidade de skills em 3 camadas,
min-rule na QuotaEngine, gate de modelo e roundtrip do store.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from nexus_platform_server import routes_admin, routes_groups
from nexus_platform_server.auth import Principal
from nexus_platform_server.config import ModelEntry, PlatformConfig
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.llm_proxy import chat_completions
from nexus_platform_server.quota import QuotaDecision, QuotaEngine
from nexus_platform_server.routes_groups import (
    GroupPatch,
    GroupPayload,
    GroupSkillPayload,
    UserLimitsPayload,
)
from nexus_platform_server.routes_skills import _skill_view, _togglable

NOW = _dt.datetime(2026, 12, 13, 12, 0, tzinfo=_dt.UTC)  # domingo, W50

SEED = "deep-research,coding-agents,brainstorm"


# ── fakes/herméticos ─────────────────────────────────────────────────────────


class _FakeAuth:
    def principal_from_bearer(self, _request: object) -> Principal:
        return Principal(user_id="master-1", role="master")


def _request(store: PlatformStore, **platform_extra: object) -> SimpleNamespace:
    platform = SimpleNamespace(store=store, auth=_FakeAuth())
    for key, value in platform_extra.items():
        setattr(platform, key, value)
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(platform=platform)))


def _config(
    tmp_path: Path, seed: str | None = SEED, models: list[dict] | None = None
) -> PlatformConfig:
    entries: dict[str, ModelEntry] = {}
    default_model: str | None = None
    for m in models or []:
        entry = ModelEntry(
            name=m["name"],
            base_url="http://127.0.0.1:1/v1",
            api_key_env="PLATFORM_TEST_UPSTREAM_KEY",
            upstream_model=m.get("model", m["name"]),
            input_price_per_mtok=30.0,
            output_price_per_mtok=30.0,
            default=bool(m.get("default", False)),
        )
        entries[entry.name] = entry
        if entry.default:
            default_model = entry.name
    if default_model is None and entries:
        default_model = next(iter(entries))
    return PlatformConfig(
        data_dir=tmp_path,
        gateway_base_url="http://127.0.0.1:18999",
        jwt_ttl_minutes=30,
        worker_idle_secs=1800,
        worker_cap=16,
        spawn_timeout_secs=10,
        sweep_secs=30,
        seed_skills=seed,
        bridge_tools=[],
        default_model=default_model,
        models=entries,
    )


def _store(tmp_path: Path) -> PlatformStore:
    """Grupo g1 (quota 1.00, weekly 25%) + usuário u1 nele."""
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan("g1", "team", 1.00, 25, 0, 20, "pool")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    return store


# ── CRUD de grupos (rotas) ───────────────────────────────────────────────────


def test_group_crud_routes(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store)

    created = routes_groups.create_group_route(
        GroupPayload(name="team", quota_monthly_usd=5.0, flags={"models": ["m1"]}), request
    )
    assert created["name"] == "team"
    assert created["quota_monthly_usd"] == 5.0
    assert json.loads(created["flags_json"]) == {"models": ["m1"]}

    assert [g["id"] for g in routes_groups.list_groups_route(request)] == [created["id"]]

    patched = routes_groups.patch_group_route(
        created["id"], GroupPatch(quota_monthly_usd=3.0), request
    )
    assert patched["quota_monthly_usd"] == 3.0
    assert patched["gate_weekly_pct"] == 25  # campo ausente no PATCH fica intocado
    assert patched["flags_json"] == created["flags_json"]

    with pytest.raises(HTTPException) as exc:
        routes_groups.patch_group_route("plan-nope", GroupPatch(name="x"), request)
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        routes_groups.create_group_route(GroupPayload(name="team"), request)
    assert exc.value.status_code == 409


def test_admin_plans_compat_shares_implementation(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    request = _request(store)

    created = routes_admin.create_plan(
        routes_admin.PlanPayload(name="legado", quota_monthly_usd=2.0), request
    )
    assert created["name"] == "legado"
    assert routes_admin.list_plans(request)[0]["id"] == created["id"]
    # mesmo registro `plans` — visível pela superfície nova
    assert any(g["id"] == created["id"] for g in routes_groups.list_groups_route(request))


# ── skills por grupo (rotas + visibilidade em 3 camadas) ─────────────────────


def test_group_skill_routes(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request = _request(store)

    out = routes_groups.put_group_skill(
        "g1", "pesquisa-web", GroupSkillPayload(enabled=True), request
    )
    assert out == {"group_id": "g1", "skill": "pesquisa-web", "enabled": True}
    routes_groups.put_group_skill("g1", "deep-research", GroupSkillPayload(enabled=False), request)
    assert store.get_group_skills("g1") == {"pesquisa-web": True, "deep-research": False}

    assert routes_groups.delete_group_skill("g1", "deep-research", request)["removed"] is True
    assert routes_groups.delete_group_skill("g1", "nunca-houve", request)["removed"] is False
    assert store.get_group_skills("g1") == {"pesquisa-web": True}

    with pytest.raises(HTTPException) as exc:
        routes_groups.put_group_skill("plan-nope", "x", GroupSkillPayload(enabled=True), request)
    assert exc.value.status_code == 404


def test_visibility_without_group_rows_is_seed_plus_grants(tmp_path: Path) -> None:
    store, config = _store(tmp_path), _config(tmp_path)
    assert _togglable(store, config, "u1") == [
        "brainstorm",
        "coding-agents",
        "deep-research",
    ]
    store.grant_skill("u1", "editorial-ghostwriter")
    assert "editorial-ghostwriter" in _togglable(store, config, "u1")


def test_group_grant_adds_beyond_seed(tmp_path: Path) -> None:
    store, config = _store(tmp_path), _config(tmp_path)
    store.set_group_skill("g1", "pesquisa-web", True)
    assert "pesquisa-web" in _togglable(store, config, "u1")


def test_group_deny_removes_from_seed(tmp_path: Path) -> None:
    store, config = _store(tmp_path), _config(tmp_path)
    store.set_group_skill("g1", "deep-research", False)
    universe = _togglable(store, config, "u1")
    assert "deep-research" not in universe
    view = _skill_view(store, config, "u1")
    assert all(s["name"] != "deep-research" for s in view["skills"])


def test_user_override_disables_after_group_grant(tmp_path: Path) -> None:
    store, config = _store(tmp_path), _config(tmp_path)
    store.set_group_skill("g1", "pesquisa-web", True)
    store.set_skill_override("u1", "pesquisa-web", False)
    entry = next(
        s for s in _skill_view(store, config, "u1")["skills"] if s["name"] == "pesquisa-web"
    )
    assert entry["enabled"] is False


def test_group_rows_are_scoped_to_their_group(tmp_path: Path) -> None:
    store, config = _store(tmp_path), _config(tmp_path)
    store.create_plan("g2", "outro", None, 25, 0, 20, "pool")
    store.create_user("u2", "u2@x.com", "h", "user", "g2", str(tmp_path / "home2"))
    store.set_group_skill("g1", "pesquisa-web", True)
    assert "pesquisa-web" not in _togglable(store, config, "u2")
    assert "pesquisa-web" in _togglable(store, config, "u1")


# ── user_limits: o MAIS RESTRITIVO vence no mensal ──────────────────────────


def test_user_limit_smaller_than_group_blocks_earlier(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan("g1", "team", 1.00, 100, 0, 20, "pool")  # weekly = mensal
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    plan = store.get_plan("g1")
    store.set_user_limit("u1", 0.50)

    assert engine.check_and_reserve("u1", plan, 0.30, NOW).allowed
    engine.reconcile("u1", 0.30, 0.30, model="m", now=NOW)
    # sem limite passaria (0.30 + 0.25 ≤ 1.00); com limite 0.50 bloqueia antes
    decision = engine.check_and_reserve("u1", plan, 0.25, NOW)
    assert not decision.allowed
    assert decision.gate == "monthly"


def test_user_limit_larger_than_group_does_not_loosen(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan("g1", "team", 1.00, 100, 0, 20, "pool")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    plan = store.get_plan("g1")
    store.set_user_limit("u1", 5.00)

    assert engine.check_and_reserve("u1", plan, 0.90, NOW).allowed
    engine.reconcile("u1", 0.90, 0.90, model="m", now=NOW)
    decision = engine.check_and_reserve("u1", plan, 0.20, NOW)
    assert not decision.allowed  # teto do grupo (1.00) continua valendo
    assert decision.gate == "monthly"
    assert engine.snapshot("u1", plan, NOW)["allowance_usd"] == pytest.approx(1.00)


def test_limit_applies_even_to_unlimited_group(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan("g-free", "free", None, 100, 0, 20, "pool")  # ilimitado, weekly=mensal
    store.create_user("u1", "u1@x.com", "h", "user", "g-free", str(tmp_path / "home"))
    plan = store.get_plan("g-free")
    store.set_user_limit("u1", 0.25)

    assert engine.check_and_reserve("u1", plan, 0.20, NOW).allowed
    engine.reconcile("u1", 0.20, 0.20, model="m", now=NOW)
    decision = engine.check_and_reserve("u1", plan, 0.10, NOW)
    assert not decision.allowed and decision.gate == "monthly"

    # remover a linha volta a "seguir o grupo" (ilimitado) imediatamente
    store.set_user_limit("u1", None)
    assert engine.check_and_reserve("u1", plan, 0.10, NOW).allowed
    assert engine.snapshot("u1", plan, NOW)["unlimited"] is True


def test_removing_limit_on_limited_group_applies_next_period(tmp_path: Path) -> None:
    """Afrouxar no MEIO do período não reabre o mês corrente: allowance é
    snapshot do período (mesma semântica de editar o plano). O mês seguinte
    nasce no teto do grupo."""
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan("g1", "team", 1.00, 100, 0, 20, "pool")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    plan = store.get_plan("g1")
    store.set_user_limit("u1", 0.50)

    assert engine.check_and_reserve("u1", plan, 0.40, NOW).allowed
    engine.reconcile("u1", 0.40, 0.40, model="m", now=NOW)
    store.set_user_limit("u1", None)

    next_month = NOW + _dt.timedelta(days=31)
    snap = engine.snapshot("u1", plan, next_month)
    assert snap["allowance_usd"] == pytest.approx(1.00)  # de volta ao grupo
    assert engine.check_and_reserve("u1", plan, 0.30, next_month).allowed


def test_limit_set_mid_period_clamps_existing_state(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan("g1", "team", 1.00, 100, 0, 20, "pool")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    plan = store.get_plan("g1")

    assert engine.check_and_reserve("u1", plan, 0.40, NOW).allowed
    engine.reconcile("u1", 0.40, 0.40, model="m", now=NOW)
    store.set_user_limit("u1", 0.50)  # estado já existia com allowance 1.00
    decision = engine.check_and_reserve("u1", plan, 0.20, NOW)
    assert not decision.allowed and decision.gate == "monthly"


def test_weekly_gate_percentage_stays_with_the_group(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan("g1", "team", 1.00, 25, 0, 20, "pool")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    plan = store.get_plan("g1")
    store.set_user_limit("u1", 0.50)

    snap = engine.snapshot("u1", plan, NOW)
    # allowance efetivo = min(1.00, 0.50); gate semanal = pct do GRUPO × efetivo
    assert snap["allowance_usd"] == pytest.approx(0.50)
    assert snap["week_gate_usd"] == pytest.approx(0.125)


# ── gate de modelo por grupo (flags_json.models) ─────────────────────────────


class _FakeSupervisor:
    def __init__(self, token: str, user_id: str) -> None:
        self._tokens = {token: SimpleNamespace(user_id=user_id)}

    def get_by_token(self, token: str):
        return self._tokens.get(token)


class _FakeQuota:
    def __init__(self) -> None:
        self.reserved: list = []
        self.reconciled: list = []

    def check_and_reserve(self, user_id: str, plan, est_usd: float) -> QuotaDecision:
        self.reserved.append((user_id, plan, est_usd))
        return QuotaDecision(True, None)

    def reconcile(self, user_id: str, est_usd: float, actual_usd: float, **_kw) -> None:
        self.reconciled.append((user_id, actual_usd))

    def release(self, _user_id: str, _est_usd: float) -> None:
        pass


class _FakeUpstream:
    def __init__(self) -> None:
        self.called = False

    async def post(self, _url: str, json: dict | None = None, headers: dict | None = None):
        self.called = True
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20},
            },
        )


class _LLMRequest:
    def __init__(self, platform, body: dict, token: str = "tok-1") -> None:
        self.app = SimpleNamespace(state=SimpleNamespace(platform=platform))
        self._body = body
        self.headers = {"authorization": f"Bearer {token}"}

    async def json(self) -> dict:
        return self._body


def _llm_platform(tmp_path: Path, flags: dict | None, model_names: list[str]):
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan(
        "g1", "team", None, 25, 0, 20, "pool", json.dumps(flags or {}, ensure_ascii=False)
    )
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    return SimpleNamespace(
        store=store,
        config=_config(tmp_path, seed=None, models=[{"name": n} for n in model_names]),
        quota=_FakeQuota(),
        supervisor=_FakeSupervisor("tok-1", "u1"),
        upstream_client=_FakeUpstream(),
    )


async def test_model_gate_denies_model_outside_group_list(tmp_path: Path) -> None:
    platform = _llm_platform(tmp_path, flags={"models": ["m1"]}, model_names=["m1", "m2"])
    request = _LLMRequest(
        platform, {"model": "m2", "messages": [{"role": "user", "content": "oi"}]}
    )

    response = await chat_completions(request)

    assert response.status_code == 403
    body = json.loads(response.body)
    assert body["error"]["code"] == "model_not_allowed"
    # negado ANTES da quota — nada reservado nem enviado ao upstream
    assert platform.quota.reserved == []
    assert platform.upstream_client.called is False


async def test_model_gate_allows_listed_model(tmp_path: Path) -> None:
    platform = _llm_platform(tmp_path, flags={"models": ["m1"]}, model_names=["m1", "m2"])
    request = _LLMRequest(
        platform, {"model": "m1", "messages": [{"role": "user", "content": "oi"}]}
    )

    response = await chat_completions(request)

    assert response.status_code == 200
    assert len(platform.quota.reserved) == 1
    assert platform.quota.reconciled == [("u1", pytest.approx(30.0 * 30 / 1e6))]


async def test_model_gate_defaults_to_all_when_flag_absent_or_empty(tmp_path: Path) -> None:
    for flags in (None, {"models": []}):
        platform = _llm_platform(tmp_path / f"case-{flags is not None}", flags, ["m1", "m2"])
        request = _LLMRequest(
            platform, {"model": "m2", "messages": [{"role": "user", "content": "oi"}]}
        )
        response = await chat_completions(request)
        assert response.status_code == 200, flags


# ── roundtrip do store ────────────────────────────────────────────────────────


def test_store_roundtrip(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan("g1", "team", 1.0, 25, 0, 20, "pool")

    store.set_group_skill("g1", "a", True)
    store.set_group_skill("g1", "b", False)
    store.set_group_skill("g1", "a", False)  # upsert sobrescreve
    assert store.get_group_skills("g1") == {"a": False, "b": False}
    assert store.delete_group_skill("g1", "a") is True
    assert store.delete_group_skill("g1", "zzz") is False
    assert store.get_group_skills("g1") == {"b": False}
    assert store.get_group_skills("grupo-fantasma") == {}

    assert store.get_user_limit("u-x") is None  # ausência = segue o grupo
    store.set_user_limit("u-x", 0.5)
    store.set_user_limit("u-x", 1.5)  # update
    assert store.get_user_limit("u-x") == 1.5
    store.set_user_limit("u-x", None)  # None remove a linha
    assert store.get_user_limit("u-x") is None

    updated = store.update_plan("g1", quota_monthly_usd=3.0, name="novo")
    assert updated["quota_monthly_usd"] == 3.0
    assert updated["name"] == "novo"
    assert updated["gate_weekly_pct"] == 25  # parcial
    assert store.update_plan("plan-nope", name="x") is None
