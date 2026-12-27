# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Unit — auth/invites/sessions/realpath (invariants #9 and #10)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from nexus_platform_server.auth import AuthService
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.homes import resolve_safe
from nexus_platform_server.security import sha256_hex

from conftest import make_config


def make_auth(tmp_path: Path) -> tuple[AuthService, PlatformStore]:
    config = make_config(tmp_path / "platform")
    store = PlatformStore(config.db_path)
    return AuthService(config, store), store


async def test_bootstrap_first_user_is_master_then_closed(tmp_path):
    auth, store = make_auth(tmp_path)
    assert store.count_users() == 0
    user = auth.create_user("master@corp.com", "s3cret!", role="master", plan_id=None)
    assert user["role"] == "master"
    assert store.count_users() == 1
    assert store.get_user_by_email("master@corp.com")


async def test_login_and_revoked_session(tmp_path):
    auth, store = make_auth(tmp_path)
    auth.create_user("a@x.com", "pw123456", role="user", plan_id=None)
    issued = auth.login("a@x.com", "pw123456", user_agent="pytest")
    token = issued["token"]
    session_id = issued["session_id"]

    request = _request_with(token)
    principal = auth.principal_from_bearer(request)
    assert principal is not None and principal.user_id == issued["user"]["id"]

    # revocation kills the JWT immediately (invariant #10)
    assert store.revoke_session(session_id)
    assert auth.principal_from_bearer(request) is None
    # login errado
    with pytest.raises(Exception):
        auth.login("a@x.com", "wrong", user_agent="")


async def test_login_rate_limit(tmp_path):
    auth, _ = make_auth(tmp_path)
    for _ in range(5):
        with pytest.raises(Exception):
            auth.login("rl@x.com", "bad", user_agent="")
    with pytest.raises(Exception) as limited:
        auth.login("rl@x.com", "bad", user_agent="")
    assert "429" in str(limited.value.status_code)


async def test_invite_one_time_and_expired(tmp_path):

    auth, store = make_auth(tmp_path)
    store.default_plan_id()
    store.create_invite("tok-ok", "new@x.com", None, "2999-01-01T00:00:00+00:00", "m")
    store.create_invite("tok-old", "old@x.com", None, "2000-01-01T00:00:00+00:00", "m")

    issued = auth.accept_invite("tok-ok", "pw123456", user_agent="")
    assert issued["user"]["email"] == "new@x.com"
    with pytest.raises(Exception):
        auth.accept_invite("tok-ok", "pw123456", user_agent="")  # one-time
    with pytest.raises(Exception) as expired:
        auth.accept_invite("tok-old", "pw123456", user_agent="")
    assert "expired" in str(expired.value.detail)


async def test_device_token_authenticates_and_revokes(tmp_path):
    auth, store = make_auth(tmp_path)
    user = auth.create_user("d@x.com", "pw123456", role="user", plan_id=None)
    device_token = "devtok-123"
    store.create_device("dev-1", str(user["id"]), "notebook", "satellite", sha256_hex(device_token))
    principal = auth.principal_from_bearer(_request_with(device_token))
    assert principal is not None and principal.device_id == "dev-1"
    assert principal.session_id is None
    store.revoke_device("dev-1")
    assert auth.principal_from_bearer(_request_with(device_token)) is None


def _request_with(token: str):
    class FakeRequest:
        headers = {"authorization": f"Bearer {token}"}

    return FakeRequest()


def test_realpath_containment(tmp_path):
    home = tmp_path / "home"
    (home / "sub").mkdir(parents=True)
    ok = resolve_safe(home, "sub/file.txt")
    assert ok == (home / "sub" / "file.txt").resolve()
    for evil in ("../outside", "sub/../../outside", "/etc/passwd", "a/../../../../etc"):
        with pytest.raises(PermissionError):
            resolve_safe(home, evil)


async def test_gateway_auth_flow_end_to_end(tmp_path, app_config):
    app_config.data_dir.mkdir(parents=True, exist_ok=True)
    app = _app_with(app_config)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        status = (await client.get("/auth/status")).json()
        assert status == {"users": 0, "bootstrap_open": True, "edition": "server"}
        boot = await client.post(
            "/auth/bootstrap", json={"email": "m@corp.com", "password": "pw123456"}
        )
        assert boot.status_code == 200
        master_token = boot.json()["token"]
        again = await client.post(
            "/auth/bootstrap", json={"email": "x@corp.com", "password": "pw123456"}
        )
        assert again.status_code == 403
        me = await client.get("/auth/me", headers={"Authorization": f"Bearer {master_token}"})
        assert me.status_code == 200
        assert me.json()["role"] == "master"
        assert me.json()["quota"]["unlimited"] is True
        plan = await client.post(
            "/admin/plans",
            headers={"Authorization": f"Bearer {master_token}"},
            json={"name": "team", "quota_monthly_usd": 5.0},
        )
        assert plan.status_code == 200
        forbidden = await client.post(
            "/admin/plans",
            json={"name": "nope"},
        )
        assert forbidden.status_code == 401  # without a token it does not even get in
    import shutil

    shutil.rmtree(app_config.data_dir, ignore_errors=True)


def _app_with(config):
    from nexus_platform_server.app import create_app

    return create_app(config)


async def test_language_preference_roundtrip_and_validation(tmp_path, app_config):
    """i18n: language stored on the account; None = follow the browser; invalid = 422."""
    app_config.data_dir.mkdir(parents=True, exist_ok=True)
    app = _app_with(app_config)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        boot = await client.post(
            "/auth/bootstrap", json={"email": "m@corp.com", "password": "pw123456"}
        )
        h = {"Authorization": f"Bearer {boot.json()['token']}"}
        assert (await client.get("/auth/me", headers=h)).json()["language"] is None
        for lang in ("es", "en", "pt"):
            r = await client.patch("/auth/me", headers=h, json={"language": lang})
            assert r.status_code == 200 and r.json()["language"] == lang
            assert (await client.get("/auth/me", headers=h)).json()["language"] == lang
        bad = await client.patch("/auth/me", headers=h, json={"language": "de"})
        assert bad.status_code == 422
        assert bad.json()["code"] == "language_unsupported"
        # back to automatic (browser)
        r = await client.patch("/auth/me", headers=h, json={"language": None})
        assert r.status_code == 200
        assert (await client.get("/auth/me", headers=h)).json()["language"] is None
        # no token: 401
        assert (await client.patch("/auth/me", json={"language": "en"})).status_code == 401


async def test_auth_and_invite_errors_carry_stable_codes_for_the_ui(tmp_path):
    """i18n: the UI translates by `code`, never by the `detail` text."""
    from nexus_platform_server.errors import ApiProblem
    from nexus_platform_server.knowledge import KbError, parse_uri
    from nexus_platform_server.routes_kb import _err as kb_err

    auth, _ = make_auth(tmp_path)
    auth.create_user("a@x.com", "pw123456", role="user", plan_id=None)

    def problem(fn, *args):
        with pytest.raises(ApiProblem) as exc:
            fn(*args)
        return exc.value.code, exc.value.status_code

    assert problem(auth.login, "a@x.com", "wrong", "") == ("invalid_credentials", 401)
    assert problem(auth.accept_invite, "nope", "pw123456") == ("invite_not_found", 404)
    with pytest.raises(KbError) as kb:
        parse_uri("http://x")
    problem_kb = kb_err(kb.value)
    assert (problem_kb.code, problem_kb.status_code) == ("kb_uri_scheme", 400)


async def test_password_reset_flow(tmp_path):
    import datetime as dt

    from nexus_platform_server.errors import ApiProblem

    auth, store = make_auth(tmp_path)
    user = auth.create_user("r@x.com", "oldpass123", role="user", plan_id=None)
    old = auth.login("r@x.com", "oldpass123")

    def issue(token: str, hours: int = 1) -> None:
        exp = (dt.datetime.now(dt.UTC) + dt.timedelta(hours=hours)).isoformat()
        store.create_password_reset(sha256_hex(token), user["id"], exp, "admin")

    issue("tok1")
    with pytest.raises(ApiProblem) as short:
        auth.reset_password("tok1", "short")
    assert short.value.code == "password_too_short"

    issued = auth.reset_password("tok1", "newpass123")
    assert auth.login("r@x.com", "newpass123")["token"]
    with pytest.raises(ApiProblem):
        auth.login("r@x.com", "oldpass123")
    # old sessions died; the new one is valid
    assert store.get_active_session(old["session_id"]) is None
    assert store.get_active_session(issued["session_id"]) is not None
    # single use
    with pytest.raises(ApiProblem) as used:
        auth.reset_password("tok1", "another123")
    assert used.value.code == "reset_used"
    # unknown and expired token
    with pytest.raises(ApiProblem) as nf:
        auth.reset_password("nope", "newpass123")
    assert nf.value.code == "reset_not_found"
    issue("tok2", hours=-1)
    with pytest.raises(ApiProblem) as exp:
        auth.reset_password("tok2", "newpass123")
    assert exp.value.code == "reset_expired"
    # issuing a new one invalidates the previous pending one
    issue("tok3")
    issue("tok4")
    with pytest.raises(ApiProblem) as sup:
        auth.reset_password("tok3", "newpass123")
    assert sup.value.code == "reset_used"


async def test_change_password(tmp_path):
    from nexus_platform_server.errors import ApiProblem

    auth, store = make_auth(tmp_path)
    auth.create_user("c@x.com", "oldpass123", role="user", plan_id=None)
    a = auth.login("c@x.com", "oldpass123")
    b = auth.login("c@x.com", "oldpass123")
    uid = a["user"]["id"]
    with pytest.raises(ApiProblem) as bad:
        auth.change_password(uid, "wrong", "newpass123", a["session_id"])
    assert bad.value.code == "invalid_credentials"
    with pytest.raises(ApiProblem) as short:
        auth.change_password(uid, "oldpass123", "short", a["session_id"])
    assert short.value.code == "password_too_short"
    assert auth.change_password(uid, "oldpass123", "newpass123", a["session_id"]) == 1
    assert store.get_active_session(a["session_id"]) is not None
    assert store.get_active_session(b["session_id"]) is None
    assert auth.login("c@x.com", "newpass123")
