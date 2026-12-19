# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""GET /api/sessions/overview — merge worker × usage_events do gateway.

Cobertura: agregação por sessão no PlatformStore.session_usage (GROUP BY
session_id: tokens in+out, custo, calls, último ts, filtro por usuário);
endpoint com fetch do worker simulado via httpx.MockTransport (sessões de 2
usuários, incl. arquivada), merge com usage, ordenação por last_activity,
isolamento do não-admin, worker falhando não derruba o endpoint, clamp do
limit. Bot_name vem do GET /bots do worker (best-effort).

Hermético: store real em tmp_path, workers simulados com MockTransport e
supervisor fake — nada de rede ou subprocesso.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from nexus_platform_server import routes_sessions
from nexus_platform_server.auth import Principal
from nexus_platform_server.db import PlatformStore

# ── fakes (mesmo estilo de test_models_router) ───────────────────────────────


class _FakeAuth:
    def __init__(self, user_id: str, role: str) -> None:
        self.user_id, self.role = user_id, role

    def principal_from_bearer(self, _request: object) -> Principal:
        return Principal(user_id=self.user_id, role=self.role)


class _FakeSupervisor:
    """ensure(uid) devolve o handle pré-registrado (worker já rodando);
    status() lista quem está vivo — mesma superfície do WorkerSupervisor
    usada pelo endpoint, sem spawn."""

    def __init__(self, handles: dict[str, Any]) -> None:
        self.handles = handles
        self.ensure_calls: list[str] = []

    def status(self) -> list[dict[str, Any]]:
        return [{"user_id": uid} for uid in self.handles]

    async def ensure(self, user_id: str) -> Any:
        self.ensure_calls.append(user_id)
        handle = self.handles.get(user_id)
        if handle is None:
            raise RuntimeError(f"worker unavailable: {user_id}")
        return handle


class _FakeWorker:
    """Worker simulado: GET /sessions (ativas + ?archived=true) e /bots."""

    def __init__(
        self,
        sessions: list[dict[str, Any]],
        bots: list[dict[str, Any]] | None = None,
        *,
        fail: bool = False,
    ) -> None:
        self.params_seen: list[dict[str, str]] = []
        self._sessions = sessions
        self._bots = bots or []
        self._fail = fail
        # mesmo contrato do make_client (worker_handle): base_url dummy +
        # transport que roteia a chamada
        self.client = httpx.AsyncClient(
            base_url="http://worker", transport=httpx.MockTransport(self._handle)
        )

    @property
    def alive(self) -> bool:
        return not self._fail

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self._fail:
            raise httpx.ConnectError("boom", request=request)
        params = {k: v for k, v in request.url.params.items()}
        if request.url.path == "/sessions":
            self.params_seen.append(params)
            archived = params.get("archived") == "true"
            rows = [s for s in self._sessions if bool(s.get("archived")) == archived]
            return httpx.Response(200, json=rows)
        if request.url.path == "/bots":
            return httpx.Response(200, json=self._bots)
        return httpx.Response(404, json={"detail": "nope"})


def _request(
    store: PlatformStore,
    supervisor: _FakeSupervisor,
    *,
    user_id: str = "admin-1",
    role: str = "master",
):
    platform = SimpleNamespace(store=store, auth=_FakeAuth(user_id, role), supervisor=supervisor)
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(platform=platform)))


def _store_with_users(tmp_path: Path) -> PlatformStore:
    store = PlatformStore(tmp_path / "platform.db")
    store.create_user("admin-1", "admin@x.com", "h", "master", None, str(tmp_path / "h1"))
    store.create_user("u2", "u2@x.com", "h", "user", None, str(tmp_path / "h2"))
    return store


# ── agregação no db.py ───────────────────────────────────────────────────────


def test_session_usage_groups_by_session(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    store.insert_usage("u1", "llm", "m", 10, 20, 0.01, session_id="s1", ts="2026-01-01T00:00:00+00:00")
    store.insert_usage("u1", "llm", "m", 5, 7, 0.02, session_id="s1", ts="2026-01-02T00:00:00+00:00")
    store.insert_usage("u1", "llm", "m", 100, 200, 0.5, session_id="s2", ts="2026-01-03T00:00:00+00:00")
    store.insert_usage("u1", "embedding", "e", 9, 0, 0.0, session_id=None)  # sem sessão: fora
    store.insert_usage("u2", "llm", "m", 1, 1, 0.001, session_id="s1", ts="2026-01-04T00:00:00+00:00")

    usage = store.session_usage()
    assert set(usage) == {"s1", "s2"}
    assert usage["s1"]["tokens"] == 10 + 20 + 5 + 7 + 1 + 1  # in+out de ambos os usuários
    assert usage["s1"]["calls"] == 3
    assert usage["s1"]["last_ts"] == "2026-01-04T00:00:00+00:00"  # MAX(ts)
    assert usage["s1"]["cost_usd"] == pytest.approx(0.01 + 0.02 + 0.001)
    assert usage["s2"]["tokens"] == 300
    assert usage["s2"]["calls"] == 1

    # filtro por usuário isola a sessão
    mine = store.session_usage(user_id="u1")
    assert set(mine) == {"s1", "s2"}
    assert mine["s1"]["tokens"] == 42
    assert mine["s1"]["calls"] == 2


# ── helpers de cenário ───────────────────────────────────────────────────────


def _worker_sessions_u2() -> list[dict[str, Any]]:
    return [
        {  # arquivada — vem só na chamada ?archived=true
            "id": "s-arch",
            "title": "conversa antiga",
            "created_at": 1700000000,
            "updated_at": 1700001000,
            "project_id": "bot-1",
            "archived": 1,
        },
        {
            "id": "s-2",
            "title": "thread do u2",
            "created_at": 1700002000,
            "updated_at": 1700009000,
            "project_id": "bot-2",
            "archived": 0,
        },
    ]


def _worker_sessions_admin() -> list[dict[str, Any]]:
    return [
        {
            "id": "s-1",
            "title": "master",
            "created_at": 1700003000,
            "updated_at": 1700010000,  # mais recente de todas
            "project_id": None,  # chat sem bot (unprojected)
            "archived": 0,
        },
    ]


def _overview_platform(tmp_path: Path, *, user_id: str = "admin-1", role: str = "master"):
    store = _store_with_users(tmp_path)
    w_admin = _FakeWorker(_worker_sessions_admin(), bots=[{"id": "bot-1", "name": "Pesquisador"}])
    w_u2 = _FakeWorker(
        _worker_sessions_u2(),
        bots=[{"id": "bot-1", "name": "Pesquisador"}, {"id": "bot-2", "name": "Redator"}],
    )
    supervisor = _FakeSupervisor({"admin-1": w_admin, "u2": w_u2})
    request = _request(store, supervisor, user_id=user_id, role=role)
    return store, supervisor, request


# ── endpoint ─────────────────────────────────────────────────────────────────


async def test_admin_overview_merges_two_users_and_sorts(tmp_path: Path) -> None:
    store, supervisor, request = _overview_platform(tmp_path)
    store.insert_usage("u2", "llm", "m", 10, 20, 0.10, session_id="s-2")
    store.insert_usage("u2", "llm", "m", 1, 2, 0.05, session_id="s-2")
    store.insert_usage("u2", "llm", "m", 3, 4, 0.20, session_id="s-arch")

    resp = await routes_sessions.sessions_overview(request)
    assert resp["sessions"][0]["session_id"] == "s-1"  # updated 1700010000 — mais recente
    assert [s["session_id"] for s in resp["sessions"]] == ["s-1", "s-2", "s-arch"]

    by_sid = {s["session_id"]: s for s in resp["sessions"]}
    master = by_sid["s-1"]
    assert master["user_id"] == "admin-1" and master["email"] == "admin@x.com"
    assert master["bot_id"] is None and master["bot_name"] is None
    assert master["tokens"] == 0 and master["cost_usd"] == 0.0 and master["calls"] == 0
    assert master["created_at"] == "2023-11-14T23:03:20+00:00"
    assert master["last_activity"] == "2023-11-15T01:00:00+00:00"

    thread = by_sid["s-2"]
    assert thread["bot_id"] == "bot-2" and thread["bot_name"] == "Redator"  # do /bots do worker
    assert thread["tokens"] == 10 + 20 + 1 + 2
    assert thread["cost_usd"] == pytest.approx(0.15)
    assert thread["calls"] == 2
    assert thread["running"] is False  # sem fonte barata — sempre False
    assert thread["last_message_preview"] == ""  # core não expõe preview — sempre ""

    archived = by_sid["s-arch"]
    assert archived["archived"] is True  # veio da chamada ?archived=true
    assert archived["bot_name"] == "Pesquisador"
    assert archived["tokens"] == 7 and archived["calls"] == 1

    # admin coletou os dois workers, e nenhum usuário de terceiro foi spawnado
    assert sorted(supervisor.ensure_calls) == ["admin-1", "u2"]


async def test_non_admin_sees_only_own_sessions(tmp_path: Path) -> None:
    store, supervisor, request = _overview_platform(tmp_path, user_id="u2", role="user")
    store.insert_usage("u2", "llm", "m", 2, 2, 0.01, session_id="s-2")

    resp = await routes_sessions.sessions_overview(request)

    assert [s["session_id"] for s in resp["sessions"]] == ["s-2", "s-arch"]
    assert all(s["user_id"] == "u2" for s in resp["sessions"])
    # ensure só do próprio — o status() do supervisor nem é consultado
    assert supervisor.ensure_calls == ["u2"]


async def test_worker_failure_does_not_break_endpoint(tmp_path: Path) -> None:
    store = _store_with_users(tmp_path)
    w_admin = _FakeWorker(_worker_sessions_admin())
    w_dead = _FakeWorker([], fail=True)  # worker de u2 off — conecta e estoura
    supervisor = _FakeSupervisor({"admin-1": w_admin, "u2": w_dead})
    request = _request(store, supervisor)

    resp = await routes_sessions.sessions_overview(request)

    assert [s["session_id"] for s in resp["sessions"]] == ["s-1"]  # só o próprio admin
    assert resp["sessions"][0]["email"] == "admin@x.com"


async def test_worker_missing_user_is_skipped(tmp_path: Path) -> None:
    # worker reportado vivo no status() mas ensure levanta (usuário apagado
    # entre status e ensure) — segue com o resto
    store = _store_with_users(tmp_path)
    w_admin = _FakeWorker(_worker_sessions_admin())
    supervisor = _FakeSupervisor({"admin-1": w_admin})  # sem handle para "u2"
    request = _request(store, supervisor)

    resp = await routes_sessions.sessions_overview(request)
    assert [s["user_id"] for s in resp["sessions"]] == ["admin-1"]


async def test_limit_clamp_reaches_worker(tmp_path: Path) -> None:
    _, supervisor, request = _overview_platform(tmp_path)
    w_u2 = supervisor.handles["u2"]

    await routes_sessions.sessions_overview(request, limit=0)
    await routes_sessions.sessions_overview(request, limit=99999)

    # clamp [1, 500] aplicado antes de chegar ao worker (as duas chamadas
    # /sessions de cada overview, ativas + arquivadas)
    assert w_u2.params_seen == [
        {"limit": "1"}, {"limit": "1", "archived": "true"},
        {"limit": "500"}, {"limit": "500", "archived": "true"},
    ]


async def test_default_limit_is_200(tmp_path: Path) -> None:
    _, supervisor, request = _overview_platform(tmp_path)
    w_u2 = supervisor.handles["u2"]

    await routes_sessions.sessions_overview(request)

    assert w_u2.params_seen == [
        {"limit": "200"}, {"limit": "200", "archived": "true"},
    ]


async def test_limit_cuts_merged_result(tmp_path: Path) -> None:
    # com limit=1 só a sessão mais recente sobrevive, mesmo vindo de 2 workers
    _, _, request = _overview_platform(tmp_path)
    resp = await routes_sessions.sessions_overview(request, limit=1)
    assert [s["session_id"] for s in resp["sessions"]] == ["s-1"]


def test_overview_row_carries_core_preview() -> None:
    import asyncio

    class _H:
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json=[
                        {"id": "s1", "title": "t", "created_at": 1, "updated_at": 2,
                         "last_message_preview": "olá mundo"}
                    ]
                    if r.url.path == "/sessions" and "archived" not in str(r.url)
                    else [],
                )
            ),
            base_url="http://w",
        )

    sup = _FakeSupervisor({"u1": _H()})
    rows = asyncio.run(routes_sessions._collect_user(sup, "u1", 10))
    assert rows[0]["last_message_preview"] == "olá mundo"
