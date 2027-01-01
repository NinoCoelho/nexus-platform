# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Groups (ex-"plans") + user→group association — backend without migration.

Group = `plans` record (same plan_id) with new vocabulary and one extra:
group_skills (enabled=1 grants beyond the seed; enabled=0 denies). The quota is
EXCLUSIVELY the group's — moving the user to another group swaps the ceiling at once
(downward; slack only in the following period). The per-group model gate
lives in flags_json {"models": [...]}. Coverage: CRUD via routes (incl.
/admin/plans compat), skills visibility in 3 layers, user
association via PUT /admin/users/{id}, model gate and store roundtrip.
"""

from __future__ import annotations

import asyncio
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
from nexus_platform_server.quota import QuotaDecision, QuotaEngine, period_key
from nexus_platform_server.routes_groups import (
    GroupPatch,
    GroupPayload,
    GroupSkillPayload,
    UserGroupPayload,
)
from nexus_platform_server.routes_skills import _skill_view, _togglable

NOW = _dt.datetime(2026, 12, 13, 12, 0, tzinfo=_dt.UTC)  # domingo, W50

SEED = "deep-research,coding-agents,brainstorm"


# ── fakes/hermetic ─────────────────────────────────────────────────────────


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
    """Group g1 (quota 1.00, weekly 25%) + user u1 in it."""
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan("g1", "team", 1.00, 25, 0, 20, "pool")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    return store


# ── group CRUD (routes) ───────────────────────────────────────────────────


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
    assert patched["gate_weekly_pct"] == 25  # field absent from the PATCH stays untouched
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
    # same `plans` record — visible through the new surface
    assert any(g["id"] == created["id"] for g in routes_groups.list_groups_route(request))


# ── skills per group (routes + 3-layer visibility) ─────────────────────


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


# ── user→group association: PUT /admin/users/{id} ─────────────────────────


def test_put_user_group_moves_user_and_returns_row(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.create_plan("g1", "team", 1.00, 25, 0, 20, "pool")
    store.create_plan("g2", "enterprise", 9.00, 50, 2, 30, "extra")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    request = _request(store)

    row = asyncio.run(routes_groups.put_user_group("u1", UserGroupPayload(group_id="g2"), request))

    assert row["id"] == "u1"
    assert row["group_id"] == "g2"
    assert row["group_name"] == "enterprise"
    assert "quota_limit" not in row  # individual knob no longer exists
    assert store.get_user("u1")["plan_id"] == "g2"  # persisted

    # same via the admin listing
    listed = routes_admin.list_users(request)
    assert listed[0]["group_id"] == "g2" and listed[0]["group_name"] == "enterprise"


def test_put_user_group_validates_user_and_group(tmp_path: Path) -> None:
    store = _store(tmp_path)
    request = _request(store)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes_groups.put_user_group("u-fantasma", UserGroupPayload(group_id="g1"), request))
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes_groups.put_user_group("u1", UserGroupPayload(group_id="plan-nope"), request))
    assert exc.value.status_code == 404

    # nothing changed on the 404s
    assert store.get_user("u1")["plan_id"] == "g1"


def test_move_group_clamps_ceiling_immediately(tmp_path: Path) -> None:
    """Moving to a more restrictive group lowers the ceiling RIGHT AWAY: the allowance of the
    current period is clamped, the consumption does NOT migrate."""
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan("g1", "team", 1.00, 100, 0, 20, "pool")  # weekly = mensal
    store.create_plan("g2", "apertado", 0.50, 100, 0, 20, "pool")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    request = _request(store)

    assert engine.check_and_reserve("u1", store.get_plan("g1"), 0.40, NOW).allowed
    engine.reconcile("u1", 0.40, 0.40, model="m", now=NOW)

    asyncio.run(routes_groups.put_user_group("u1", UserGroupPayload(group_id="g2"), request))

    snap = engine.snapshot("u1", store.get_plan("g2"), NOW)
    assert snap["allowance_usd"] == pytest.approx(0.50)  # immediate clamp
    assert snap["consumed_usd"] == pytest.approx(0.40)  # consumption does not migrate
    decision = engine.check_and_reserve("u1", store.get_plan("g2"), 0.20, NOW)
    assert not decision.allowed and decision.gate == "monthly"


def test_move_group_loosening_applies_next_period(tmp_path: Path) -> None:
    """Moving to a more generous group does NOT reopen the current month: the allowance is a
    snapshot of the period; the next month is born at the new group's ceiling."""
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan("g1", "team", 1.00, 100, 0, 20, "pool")
    store.create_plan("g2", "enterprise", 5.00, 100, 0, 20, "pool")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    request = _request(store)

    assert engine.check_and_reserve("u1", store.get_plan("g1"), 0.90, NOW).allowed
    engine.reconcile("u1", 0.90, 0.90, model="m", now=NOW)
    asyncio.run(routes_groups.put_user_group("u1", UserGroupPayload(group_id="g2"), request))

    # current month: stays on the old snapshot (1.00, with 0.90 eaten)
    decision = engine.check_and_reserve("u1", store.get_plan("g2"), 0.20, NOW)
    assert not decision.allowed and decision.gate == "monthly"

    next_month = NOW + _dt.timedelta(days=31)
    snap = engine.snapshot("u1", store.get_plan("g2"), next_month)
    assert snap["allowance_usd"] == pytest.approx(5.00)  # grupo novo
    assert engine.check_and_reserve("u1", store.get_plan("g2"), 1.00, next_month).allowed


def test_move_to_unlimited_group_is_unlimited_now(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    engine = QuotaEngine(store)
    store.create_plan("g1", "team", 1.00, 100, 0, 20, "pool")
    store.create_plan("g-free", "free", None, 100, 0, 20, "pool")
    store.create_user("u1", "u1@x.com", "h", "user", "g1", str(tmp_path / "home"))
    request = _request(store)

    assert engine.check_and_reserve("u1", store.get_plan("g1"), 0.90, NOW).allowed
    engine.reconcile("u1", 0.90, 0.90, model="m", now=NOW)
    asyncio.run(routes_groups.put_user_group("u1", UserGroupPayload(group_id="g-free"), request))

    snap = engine.snapshot("u1", store.get_plan("g-free"), NOW)
    assert snap["unlimited"] is True
    assert engine.check_and_reserve("u1", store.get_plan("g-free"), 5.00, NOW).allowed


def test_user_quota_snapshot_route(tmp_path: Path) -> None:
    store, config = _store(tmp_path), _config(tmp_path)
    request = _request(store, quota=QuotaEngine(store), config=config)

    snap = routes_groups.get_user_quota("u1", request)
    assert snap["allowance_usd"] == pytest.approx(1.00)
    assert snap["period"] == period_key(_dt.datetime.now(_dt.UTC))

    with pytest.raises(HTTPException) as exc:
        routes_groups.get_user_quota("u-fantasma", request)
    assert exc.value.status_code == 404


def test_revoke_user_sessions_route(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.create_user("u1", "u1@x.com", "h", "user", None, str(tmp_path / "home"))
    store.create_session("s1", "u1", "hash1", "2099-01-01T00:00:00+00:00")
    store.create_session("s2", "u1", "hash2", "2099-01-01T00:00:00+00:00")
    store.create_session("s3", "u1", "hash3", "2099-01-01T00:00:00+00:00")
    store.revoke_session("s3")
    request = _request(store)

    out = routes_admin.revoke_user_sessions("u1", request)
    assert out == {"revoked": 2}  # only the ACTIVE ones

    assert store.get_active_session("s1") is None
    assert store.get_active_session("s2") is None

    with pytest.raises(HTTPException) as exc:
        routes_admin.revoke_user_sessions("u-fantasma", request)
    assert exc.value.status_code == 404


def test_usage_summary_window_filters_by_ts(tmp_path: Path) -> None:
    """Window start/end of the /admin/usage route — basis of the 'month's usage' in the
    user's dialog."""
    store = PlatformStore(tmp_path / "platform.db")
    store.create_user("u1", "u1@x.com", "h", "user", None, str(tmp_path / "home"))
    store.insert_usage("u1", "llm", "m", 10, 10, 0.10, ts="2026-11-20T00:00:00+00:00")
    store.insert_usage("u1", "llm", "m", 10, 10, 0.30, ts="2026-12-05T00:00:00+00:00")

    assert store.usage_summary("u1")["rows"][0]["cost_usd"] == pytest.approx(0.40)
    month = store.usage_summary("u1", start_iso="2026-12-01", end_iso="2026-12-31")
    assert month["rows"][0]["cost_usd"] == pytest.approx(0.30)
    assert month["rows"][0]["calls"] == 1


# ── per-group model gate (flags_json.models) ─────────────────────────────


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
    # denied BEFORE the quota — nothing reserved nor sent to the upstream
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


# ── store roundtrip ────────────────────────────────────────────────────────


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

    # user→group association: validates existence on both sides
    store.create_user("u-x", "u-x@x.com", "h", "user", None, str(tmp_path / "home"))
    assert store.set_user_group("u-x", "g1") is True
    assert store.get_user("u-x")["plan_id"] == "g1"
    assert store.set_user_group("u-x", "plan-nope") is False
    assert store.set_user_group("u-fantasma", "g1") is False
    assert store.get_user("u-x")["plan_id"] == "g1"  # 404 changes nothing

    # revoke_all_sessions counts only the active ones
    store.create_session("sx1", "u-x", "h1", "2099-01-01T00:00:00+00:00")
    store.create_session("sx2", "u-x", "h2", "2099-01-01T00:00:00+00:00")
    store.revoke_session("sx2")
    assert store.revoke_all_sessions("u-x") == 1
    assert store.list_sessions("u-x")[0]["revoked_at"] is not None

    updated = store.update_plan("g1", quota_monthly_usd=3.0, name="novo")
    assert updated["quota_monthly_usd"] == 3.0
    assert updated["name"] == "novo"
    assert updated["gate_weekly_pct"] == 25  # parcial
    assert store.update_plan("plan-nope", name="x") is None
