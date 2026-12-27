"""/auth HTTP behaviour that must hold regardless of internal hardening:
bootstrap, login, invite acceptance, reset, password change, logout."""

from __future__ import annotations

import httpx
import pytest

from conftest import make_config
from nexus_platform_server.app import create_app

PW = "pw123456"


@pytest.fixture
def app(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spa</html>")
    monkeypatch.setenv("NEXUS_PLATFORM_WEB_DIST", str(dist))
    return create_app(make_config(tmp_path / "platform"))


@pytest.fixture
def c(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _h(tok):
    return {"Authorization": f"Bearer {tok}"}


async def _bootstrap(c, email="m@x.com"):
    r = await c.post("/auth/bootstrap", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return r.json()["token"]


async def _invite(c, master_tok, email):
    r = await c.post("/admin/invites", json={"email": email}, headers=_h(master_tok))
    assert r.status_code == 200, r.text
    return r.json()["token"]


async def test_status_then_bootstrap_closes(c):
    assert (await c.get("/auth/status")).json() == {"users": 0, "bootstrap_open": True, "edition": "server"}
    tok = await _bootstrap(c)
    assert (await c.get("/auth/status")).json()["bootstrap_open"] is False
    me = (await c.get("/auth/me", headers=_h(tok))).json()
    assert me["role"] == "master" and me["email"] == "m@x.com"
    again = await c.post("/auth/bootstrap", json={"email": "evil@x.com", "password": PW})
    assert again.status_code == 403


async def test_login_wrong_password_and_unknown_user_are_indistinguishable_401(c):
    await _bootstrap(c)
    bad = await c.post("/auth/login", json={"email": "m@x.com", "password": "nope-nope"})
    ghost = await c.post("/auth/login", json={"email": "ghost@x.com", "password": "nope-nope"})
    assert bad.status_code == ghost.status_code == 401
    assert bad.json()["code"] == ghost.json()["code"]
    assert "token" not in bad.text


async def test_login_success_returns_working_token(c):
    await _bootstrap(c)
    r = await c.post("/auth/login", json={"email": "m@x.com", "password": PW})
    assert r.status_code == 200
    assert (await c.get("/auth/me", headers=_h(r.json()["token"]))).status_code == 200


async def test_login_is_rate_limited_after_repeated_failures(c):
    await _bootstrap(c)
    codes = [
        (await c.post("/auth/login", json={"email": "m@x.com", "password": f"bad{i}"})).status_code
        for i in range(8)
    ]
    assert codes[0] == 401 and 429 in codes
    # even the correct password is refused while limited
    assert (await c.post("/auth/login", json={"email": "m@x.com", "password": PW})).status_code == 429


async def test_me_requires_valid_token(c):
    assert (await c.get("/auth/me")).status_code == 401
    assert (await c.get("/auth/me", headers=_h("garbage"))).status_code == 401


async def test_logout_revokes_token(c):
    tok = await _bootstrap(c)
    assert (await c.post("/auth/logout", headers=_h(tok))).status_code == 200
    assert (await c.get("/auth/me", headers=_h(tok))).status_code == 401


async def test_accept_invite_creates_user_and_is_single_use(c):
    m = await _bootstrap(c)
    inv = await _invite(c, m, "new@x.com")
    ok = await c.post("/auth/accept", json={"token": inv, "password": PW})
    assert ok.status_code == 200
    assert (await c.get("/auth/me", headers=_h(ok.json()["token"]))).json()["role"] == "user"
    reuse = await c.post("/auth/accept", json={"token": inv, "password": "other-pass-1"})
    assert reuse.status_code in (400, 404)
    # the original password still works, the reuse attempt changed nothing
    assert (await c.post("/auth/login", json={"email": "new@x.com", "password": PW})).status_code == 200


async def test_accept_unknown_invite_rejected(c):
    await _bootstrap(c)
    r = await c.post("/auth/accept", json={"token": "does-not-exist", "password": PW})
    assert r.status_code == 404


async def test_accept_expired_invite_rejected(c, app):
    m = await _bootstrap(c)
    inv = await _invite(c, m, "late@x.com")
    store = app.state.platform.store
    with store.write_lock:
        store._conn.execute("UPDATE invites SET expires_at='2000-01-01T00:00:00+00:00'")
        store._conn.commit()
    r = await c.post("/auth/accept", json={"token": inv, "password": PW})
    assert r.status_code == 400
    assert (await c.post("/auth/login", json={"email": "late@x.com", "password": PW})).status_code == 401


async def test_non_master_cannot_issue_invites(c):
    m = await _bootstrap(c)
    inv = await _invite(c, m, "u@x.com")
    u = (await c.post("/auth/accept", json={"token": inv, "password": PW})).json()["token"]
    r = await c.post("/admin/invites", json={"email": "z@x.com"}, headers=_h(u))
    assert r.status_code in (401, 403)
    assert (await c.post("/admin/invites", json={"email": "z@x.com"})).status_code in (401, 403)


async def _user_with_reset(c, ttl=1):
    m = await _bootstrap(c)
    inv = await _invite(c, m, "u@x.com")
    u = (await c.post("/auth/accept", json={"token": inv, "password": PW})).json()
    uid = (await c.get("/auth/me", headers=_h(u["token"]))).json()["id"]
    link = (await c.post(f"/admin/users/{uid}/password-reset", json={"ttl_hours": ttl}, headers=_h(m))).json()["link"]
    return m, u["token"], link.split("reset=", 1)[1]


async def test_reset_changes_password_revokes_old_sessions_and_is_single_use(c):
    _, old, token = await _user_with_reset(c)
    r = await c.post("/auth/reset", json={"token": token, "password": "brand-new-pw"})
    assert r.status_code == 200
    assert (await c.get("/auth/me", headers=_h(old))).status_code == 401
    assert (await c.get("/auth/me", headers=_h(r.json()["token"]))).status_code == 200
    assert (await c.post("/auth/login", json={"email": "u@x.com", "password": PW})).status_code == 401
    assert (await c.post("/auth/login", json={"email": "u@x.com", "password": "brand-new-pw"})).status_code == 200
    again = await c.post("/auth/reset", json={"token": token, "password": "yet-another-1"})
    assert again.status_code in (400, 404)


async def test_reset_rejects_short_password_and_bad_token(c):
    _, _, token = await _user_with_reset(c)
    assert (await c.post("/auth/reset", json={"token": token, "password": "short"})).status_code == 422
    assert (await c.post("/auth/reset", json={"token": "bogus", "password": "long-enough-1"})).status_code == 404
    # a rejected short password must not have burned the token
    assert (await c.post("/auth/reset", json={"token": token, "password": "long-enough-1"})).status_code == 200


async def test_reset_expired_rejected(c, app):
    _, _, token = await _user_with_reset(c)
    store = app.state.platform.store
    with store.write_lock:
        store._conn.execute("UPDATE password_resets SET expires_at='2000-01-01T00:00:00+00:00'")
        store._conn.commit()
    assert (await c.post("/auth/reset", json={"token": token, "password": "long-enough-1"})).status_code == 400


async def test_new_reset_invalidates_previous_link(c):
    m, _, first = await _user_with_reset(c)
    uid = (await c.get("/admin/users", headers=_h(m))).json()
    uid = next(u["id"] for u in uid if u["email"] == "u@x.com")
    second = (await c.post(f"/admin/users/{uid}/password-reset", headers=_h(m))).json()["link"].split("reset=")[1]
    assert (await c.post("/auth/reset", json={"token": first, "password": "long-enough-1"})).status_code == 400
    assert (await c.post("/auth/reset", json={"token": second, "password": "long-enough-1"})).status_code == 200


async def test_change_password_flow(c):
    _, tok, _ = await _user_with_reset(c)
    no_auth = await c.post("/auth/password", json={"current_password": PW, "new_password": "new-password-1"})
    assert no_auth.status_code == 401
    wrong = await c.post("/auth/password", json={"current_password": "wrong", "new_password": "new-password-1"},
                         headers=_h(tok))
    assert wrong.status_code == 401
    short = await c.post("/auth/password", json={"current_password": PW, "new_password": "short"}, headers=_h(tok))
    assert short.status_code == 422
    ok = await c.post("/auth/password", json={"current_password": PW, "new_password": "new-password-1"},
                      headers=_h(tok))
    assert ok.status_code == 200 and ok.json()["ok"] is True
    assert (await c.get("/auth/me", headers=_h(tok))).status_code == 200  # current session kept
    assert (await c.post("/auth/login", json={"email": "u@x.com", "password": "new-password-1"})).status_code == 200


async def test_patch_me_language_validation(c):
    tok = await _bootstrap(c)
    assert (await c.patch("/auth/me", json={"language": "xx"}, headers=_h(tok))).status_code == 422
    assert (await c.patch("/auth/me", json={"language": "pt"}, headers=_h(tok))).json()["language"] == "pt"
    assert (await c.get("/auth/me", headers=_h(tok))).json()["language"] == "pt"
    assert (await c.patch("/auth/me", json={"language": None}, headers=_h(tok))).status_code == 200
    assert (await c.patch("/auth/me", json={"language": "pt"})).status_code == 401
