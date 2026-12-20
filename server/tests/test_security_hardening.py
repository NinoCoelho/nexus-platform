# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Regression tests for the gateway auth hardening (rate limit, bootstrap race,
hashed invites, 0600 secret, admin router guard, directory, relay timeout)."""

from __future__ import annotations

import os
import stat
import threading
from pathlib import Path

import httpx
import pytest
from fastapi import Request

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.auth import AuthService, LoginRateLimiter
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.errors import ApiProblem


def _auth(tmp_path: Path) -> tuple[AuthService, PlatformStore]:
    config = make_config(tmp_path / "platform")
    store = PlatformStore(config.db_path)
    return AuthService(config, store), store


def test_rate_limit_keyed_by_ip_and_email(tmp_path):
    auth, _ = _auth(tmp_path)
    auth.create_user("v@x.com", "pw123456", role="user", plan_id=None)
    for _ in range(5):  # attacker burns THEIR budget for the victim's e-mail
        with pytest.raises(ApiProblem):
            auth.login("v@x.com", "bad", client_ip="6.6.6.6")
    with pytest.raises(ApiProblem) as lim:
        auth.login("v@x.com", "bad", client_ip="6.6.6.6")
    assert lim.value.status_code == 429
    # the victim, from another IP, is not locked out
    assert auth.login("v@x.com", "pw123456", client_ip="1.1.1.1")["user"]["email"] == "v@x.com"


def test_rate_limiter_purges_and_is_thread_safe():
    rl = LoginRateLimiter(max_attempts=1000, window_secs=0)  # everything expires at once
    for i in range(50):
        rl.check(f"k{i}")
    rl.check("last")
    assert len(rl._hits) <= 2  # expired keys were swept, not accumulated

    rl2 = LoginRateLimiter(max_attempts=100, window_secs=60)
    errs: list[Exception] = []

    def hammer():
        try:
            for _ in range(25):
                rl2.check("same")
        except ApiProblem:
            pass
        except Exception as e:  # pragma: no cover
            errs.append(e)

    ts = [threading.Thread(target=hammer) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    assert len(rl2._hits["same"]) == 100  # exactly the budget, no lost updates


def test_throttle_public_endpoints(tmp_path):
    auth, _ = _auth(tmp_path)
    for _ in range(5):
        auth.throttle("accept", "9.9.9.9")
    with pytest.raises(ApiProblem) as e:
        auth.throttle("accept", "9.9.9.9")
    assert e.value.status_code == 429
    auth.throttle("accept", "8.8.8.8")


def test_bootstrap_is_atomic(tmp_path):
    auth, store = _auth(tmp_path)
    results: list[str] = []
    barrier = threading.Barrier(6)

    def go(i: int):
        barrier.wait()
        try:
            auth.bootstrap_master(f"m{i}@x.com", "pw123456")
            results.append("ok")
        except ApiProblem as e:
            results.append(e.code if hasattr(e, "code") else "err")

    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count("ok") == 1
    assert store.count_users() == 1


def test_invite_stored_hashed_and_legacy_plaintext_still_works(tmp_path):
    auth, store = _auth(tmp_path)
    store.create_invite("tok-new", "n@x.com", None, "2999-01-01T00:00:00+00:00", "m")
    rows = store.list_invites()
    assert all("tok-new" not in r["token"] for r in rows)  # no plaintext at rest
    # the stored hash is NOT itself a valid token
    assert store.get_invite(rows[0]["token"]) is None
    # legacy row (plaintext token, pre-hardening)
    store._conn.execute(
        "INSERT INTO invites(token,email,plan_id,expires_at,created_by,created_at)"
        " VALUES('legacy-tok','l@x.com',NULL,'2999-01-01T00:00:00+00:00','m','2020-01-01')"
    )
    store._conn.commit()
    assert auth.accept_invite("legacy-tok", "pw123456")["user"]["email"] == "l@x.com"
    assert auth.accept_invite("tok-new", "pw123456")["user"]["email"] == "n@x.com"


def test_invite_consumed_atomically_once(tmp_path):
    auth, store = _auth(tmp_path)
    store.create_invite("race", "r@x.com", None, "2999-01-01T00:00:00+00:00", "m")
    wins = []
    barrier = threading.Barrier(5)

    def go():
        barrier.wait()
        try:
            auth.accept_invite("race", "pw123456")
            wins.append(1)
        except Exception:
            pass

    ts = [threading.Thread(target=go) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(wins) == 1
    assert store.consume_invite("race") is False


def test_failed_accept_does_not_burn_invite(tmp_path):
    auth, store = _auth(tmp_path)
    store.create_invite("keep", "k@x.com", None, "2999-01-01T00:00:00+00:00", "m")
    orig = auth.create_user
    auth.create_user = lambda **kw: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore
    with pytest.raises(RuntimeError):
        auth.accept_invite("keep", "pw123456")
    auth.create_user = orig  # type: ignore
    assert auth.accept_invite("keep", "pw123456")["user"]["email"] == "k@x.com"


def test_jwt_secret_file_is_0600(tmp_path):
    auth, _ = _auth(tmp_path)
    path = Path(make_config(tmp_path / "platform").data_dir) / "jwt_secret"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert auth.jwt_secret == path.read_text().strip()


def test_catalog_set_rejects_bad_columns_even_under_O(tmp_path):
    store = PlatformStore(make_config(tmp_path / "platform").db_path)
    with pytest.raises(ValueError):
        store.catalog_set("x", role="evil")
    with pytest.raises(ValueError):
        store.catalog_set("x")


def test_parse_timeout_ms():
    from nexus_platform_server.relay import parse_timeout_ms

    assert parse_timeout_ms(None) == 600000
    assert parse_timeout_ms("1500") == 1500
    assert parse_timeout_ms(10**12) == 3_600_000
    assert parse_timeout_ms(-5) == 1
    assert parse_timeout_ms("abc") is None
    assert parse_timeout_ms([1]) is None


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
def app(tmp_path: Path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spa</html>")
    monkeypatch.setenv("NEXUS_PLATFORM_WEB_DIST", str(dist))
    app = create_app(make_config(tmp_path / "platform"))
    p = app.state.platform
    p.store.create_plan("dash", "Dash", None, 25, 0, 20, "pool", '{"can_dashboards": true}')
    p.auth.create_user("m@x.com", "pw123456", role="master", plan_id=None)
    p.auth.create_user("alice@x.com", "pw123456", role="user", plan_id="dash")
    return app


def _h(app, email):
    tok = app.state.platform.auth.login(email, "pw123456", user_agent="t")["token"]
    return {"Authorization": f"Bearer {tok}"}


async def test_admin_router_guard_blocks_forgotten_check(app):
    from nexus_platform_server.routes_admin import router

    @router.get("/__probe_no_check")
    def probe(request: Request):  # a handler that "forgot" _master()
        return {"leak": True}

    app.include_router(router)  # re-register the router with the new probe route
    async with _client(app) as c:
        assert (await c.get("/admin/__probe_no_check")).status_code == 401
        r = await c.get("/admin/__probe_no_check", headers=_h(app, "alice@x.com"))
        assert r.status_code == 403
        assert (await c.get("/admin/__probe_no_check", headers=_h(app, "m@x.com"))).status_code == 200
    router.routes[:] = [r for r in router.routes if getattr(r, "path", "") != "/admin/__probe_no_check"]


async def test_directory_two_char_query_does_not_enumerate_for_non_master(app):
    async with _client(app) as c:
        r = await c.get("/directory/users?q=al", headers=_h(app, "alice@x.com"))
        assert r.status_code == 200 and r.json() == {"users": []}
        r = await c.get("/directory/users?q=ali", headers=_h(app, "alice@x.com"))
        assert [u["email"] for u in r.json()["users"]] == ["alice@x.com"]
        r = await c.get("/directory/users?q=al", headers=_h(app, "m@x.com"))
        assert [u["email"] for u in r.json()["users"]] == ["alice@x.com"]


async def test_auth_endpoints_rate_limited_and_bootstrap_public_api(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("x")
    monkeypatch.setenv("NEXUS_PLATFORM_WEB_DIST", str(dist))
    app = create_app(make_config(tmp_path / "platform"))
    async with _client(app) as c:
        r = await c.post("/auth/bootstrap", json={"email": "a@x.com", "password": "pw123456"})
        assert r.status_code == 200 and r.json()["user"]["role"] == "master"
        r = await c.post("/auth/bootstrap", json={"email": "b@x.com", "password": "pw123456"})
        assert r.status_code == 403
        codes = [
            (await c.post("/auth/accept", json={"token": "nope", "password": "pw123456"})).status_code
            for _ in range(7)
        ]
        assert codes[:5] == [404] * 5 and codes[5:] == [429, 429]
