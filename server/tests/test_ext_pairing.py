# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Chrome extension pairing: short code → device token → short JWT."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from conftest import make_config
from nexus_platform_server import routes_extension as rx
from nexus_platform_server.app import create_app


@pytest.fixture(autouse=True)
def _reset_rate():
    rx._attempts.clear()
    rx._global_attempts.clear()
    rx._reauth.clear()
    yield


async def _ticket(c, tok: str, password: str = "pw123456") -> str:
    r = await c.post("/ext/reauth", json={"password": password}, headers=_h(tok))
    assert r.status_code == 200, r.text
    return r.json()["ticket"]


async def _code(c, tok: str) -> dict:
    r = await c.post("/ext/pair-code", json={"ticket": await _ticket(c, tok)}, headers=_h(tok))
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform", bridge_tools=["page"]))
    p = app.state.platform
    p.auth.create_user("a@x.com", "pw123456", role="master", plan_id=None)
    p.auth.create_user("b@x.com", "pw123456", role="user", plan_id=None)
    return app


def _login(app, email: str) -> dict:
    return app.state.platform.auth.login(email, "pw123456", user_agent="pytest")


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _h(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


async def _pair(c, app, email="a@x.com") -> dict:
    tok = _login(app, email)["token"]
    code = (await _code(c, tok))["code"]
    r = await c.post("/ext/pair", json={"code": code, "name": "Work Chrome"})
    assert r.status_code == 200, r.text
    return r.json()


async def test_pair_code_requires_auth(app):
    async with _client(app) as c:
        assert (await c.post("/ext/pair-code", json={"ticket": "x"})).status_code == 401
        assert (await c.post("/ext/reauth", json={"password": "pw123456"})).status_code == 401


async def test_code_format_and_active_limit(app):
    tok = _login(app, "a@x.com")["token"]
    async with _client(app) as c:
        codes = []
        ticket = await _ticket(c, tok)  # one ticket is enough to "generate another" within the window
        for _ in range(rx.PAIR_MAX_ACTIVE):
            r = await c.post("/ext/pair-code", json={"ticket": ticket}, headers=_h(tok))
            assert r.status_code == 200
            codes.append(r.json()["code"])
        assert all(len(x) == 9 and x[4] == "-" for x in codes)
        assert not any(ch in "".join(codes) for ch in "01OI")
        over = await c.post("/ext/pair-code", json={"ticket": ticket}, headers=_h(tok))
        assert over.status_code == 429
        assert over.json()["code"] == "pair_codes_limit"


async def test_pair_happy_path_and_secret_not_stored(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        assert out["device_token"] and out["token"] and out["user"]["email"] == "a@x.com"
        # the returned short JWT works on the extension API
        assert (await c.get("/ext/ping?client=p", headers=_h(out["token"]))).status_code == 200
    # the database stores only the hash of the device token
    rows = app.state.platform.store._conn.execute("SELECT token_hash, kind FROM devices").fetchall()
    assert [r["kind"] for r in rows] == ["chrome"]
    assert out["device_token"] not in rows[0]["token_hash"]


async def test_code_is_single_use_and_errors_are_uniform(app):
    tok = _login(app, "a@x.com")["token"]
    async with _client(app) as c:
        code = (await _code(c, tok))["code"]
        assert (await c.post("/ext/pair", json={"code": code})).status_code == 200
        reused = await c.post("/ext/pair", json={"code": code})
        wrong = await c.post("/ext/pair", json={"code": "ZZZZ-ZZZZ"})
        junk = await c.post("/ext/pair", json={"code": "x"})
        for r in (reused, wrong, junk):
            assert r.status_code == 400
            assert r.json()["code"] == "pair_code_invalid"
        # accepts lowercase and without a hyphen
        code2 = (await _code(c, tok))["code"]
        assert (await c.post("/ext/pair", json={"code": code2.lower().replace("-", "")})).status_code == 200


async def test_expired_code_is_refused(app):
    tok = _login(app, "a@x.com")["token"]
    async with _client(app) as c:
        code = (await _code(c, tok))["code"]
        app.state.platform.store._conn.execute(
            "UPDATE pairing_codes SET expires_at = '2000-01-01T00:00:00+00:00'"
        )
        app.state.platform.store._conn.commit()
        r = await c.post("/ext/pair", json={"code": code})
        assert r.status_code == 400 and r.json()["code"] == "pair_code_invalid"


async def test_pair_rate_limit(app):
    async with _client(app) as c:
        statuses = [
            (await c.post("/ext/pair", json={"code": "AAAA-AAAA"})).status_code for _ in range(7)
        ]
    assert statuses[:5] == [400] * 5
    assert 429 in statuses[5:]


async def test_device_token_renews_and_revocation_cuts_it(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        r = await c.post("/ext/device-token", json={"device_token": out["device_token"]})
        assert r.status_code == 200 and r.json()["token"] != out["token"]
        assert (await c.get("/ext/ping?client=p", headers=_h(r.json()["token"]))).status_code == 200
        # "Sign out" in the extension revokes the device
        assert (await c.post("/ext/unpair", json={"device_token": out["device_token"]})).status_code == 200
        again = await c.post("/ext/device-token", json={"device_token": out["device_token"]})
        assert again.status_code == 401 and again.json()["code"] == "device_revoked"
        assert (await c.post("/ext/device-token", json={"device_token": "lixo"})).status_code == 401


async def test_device_token_is_not_a_general_api_credential(app):
    """The long secret only exchanges for a JWT: used as a Bearer it authenticates nothing."""
    async with _client(app) as c:
        out = await _pair(c, app)
        dt = out["device_token"]
        assert (await c.get("/ext/ping?client=p", headers=_h(dt))).status_code == 401
        assert (await c.get("/auth/me", headers=_h(dt))).status_code == 401
        assert (await c.get("/ext/devices", headers=_h(dt))).status_code == 401


async def test_devices_list_and_revoke_scoped_per_user(app):
    async with _client(app) as c:
        a = await _pair(c, app, "a@x.com")
        b = await _pair(c, app, "b@x.com")
        ta = _login(app, "a@x.com")["token"]
        tb = _login(app, "b@x.com")["token"]
        la = (await c.get("/ext/devices", headers=_h(ta))).json()
        assert [d["device_id"] for d in la] == [a["device_id"]]
        assert la[0]["name"] == "Work Chrome"
        # B does not revoke A's device (404 — without leaking existence)
        r = await c.delete(f"/ext/devices/{a['device_id']}", headers=_h(tb))
        assert r.status_code == 404
        assert (await c.post("/ext/device-token", json={"device_token": a["device_token"]})).status_code == 200
        # A revokes their own via the web → the extension loses access
        assert (await c.delete(f"/ext/devices/{a['device_id']}", headers=_h(ta))).status_code == 200
        assert (await c.post("/ext/device-token", json={"device_token": a["device_token"]})).status_code == 401
        assert (await c.post("/ext/device-token", json={"device_token": b["device_token"]})).status_code == 200
        assert (await c.get("/ext/devices", headers=_h(ta))).json() == []


async def test_disabled_user_cannot_renew(app):
    async with _client(app) as c:
        out = await _pair(c, app, "b@x.com")
        uid = out["user"]["id"]
        app.state.platform.store._conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (uid,))
        app.state.platform.store._conn.commit()
        r = await c.post("/ext/device-token", json={"device_token": out["device_token"]})
        assert r.status_code == 401


async def test_chrome_token_is_not_a_satellite_credential(app):
    """The extension token does not open the satellite relay nor the satellite app endpoint."""
    store = app.state.platform.store
    async with _client(app) as c:
        out = await _pair(c, app)
    from nexus_platform_server.security import sha256_hex

    assert store.get_active_device_by_token_hash(
        sha256_hex(out["device_token"]), exclude_kinds=("chrome",)
    ) is None
    assert store.get_active_device_by_token_hash(
        sha256_hex(out["device_token"]), kinds=("chrome",)
    ) is not None


def test_default_chrome_dist_dir_is_repo_chrome_dist(monkeypatch):
    """Without an override, the package comes from <repo root>/chrome/dist (already pointed one level up)."""
    monkeypatch.delenv("NEXUS_PLATFORM_CHROME_DIST", raising=False)
    d = rx.chrome_dist_dir()
    assert d.name == "dist" and d.parent.name == "chrome"
    assert (d.parent / "manifest.json").is_file()


# ── re-authentication (step-up) to generate the code ──────────────────────────────
async def test_pair_code_needs_a_ticket(app):
    tok = _login(app, "a@x.com")["token"]
    async with _client(app) as c:
        for body in ({}, {"ticket": ""}, {"ticket": "inventado"}):
            r = await c.post("/ext/pair-code", json=body, headers=_h(tok))
            assert r.status_code == 403 and r.json()["code"] == "reauth_required"
    assert app.state.platform.store.count_active_pairing_codes(
        _login(app, "a@x.com")["user"]["id"], "chrome"
    ) == 0


async def test_wrong_password_gives_no_ticket_and_no_new_session(app):
    tok = _login(app, "a@x.com")["token"]
    store = app.state.platform.store
    before = store._conn.execute("SELECT COUNT(*) AS n FROM auth_sessions").fetchone()["n"]
    async with _client(app) as c:
        r = await c.post("/ext/reauth", json={"password": "errada"}, headers=_h(tok))
        assert r.status_code == 401 and r.json()["code"] == "invalid_credentials"
        ok = await c.post("/ext/reauth", json={"password": "pw123456"}, headers=_h(tok))
        assert ok.status_code == 200
    after = store._conn.execute("SELECT COUNT(*) AS n FROM auth_sessions").fetchone()["n"]
    assert after == before  # checking the password does not open a session


async def test_reauth_shares_the_login_attempt_budget(app):
    tok = _login(app, "a@x.com")["token"]  # 1 attempt of the budget (5/min per email)
    async with _client(app) as c:
        codes = [
            (await c.post("/ext/reauth", json={"password": "errada"}, headers=_h(tok))).status_code
            for _ in range(5)
        ]
    assert codes[:4] == [401] * 4
    assert codes[4] == 429  # exhausted together with login: not a second brute-force door


async def test_ticket_is_bound_to_user_session_and_expiry(app):
    a1 = _login(app, "a@x.com")["token"]
    a2 = _login(app, "a@x.com")["token"]  # another session of the SAME user
    b = _login(app, "b@x.com")["token"]
    async with _client(app) as c:
        ticket = await _ticket(c, a1)
        for who in (a2, b):  # a ticket from one session is not valid in another, nor for another user
            r = await c.post("/ext/pair-code", json={"ticket": ticket}, headers=_h(who))
            assert r.status_code == 403
        assert (await c.post("/ext/pair-code", json={"ticket": ticket}, headers=_h(a1))).status_code == 200
        # expires: after the window it requires the password again
        for k, (u, sid, _) in list(rx._reauth.items()):
            rx._reauth[k] = (u, sid, 0.0)
        r = await c.post("/ext/pair-code", json={"ticket": ticket}, headers=_h(a1))
        assert r.status_code == 403 and r.json()["code"] == "reauth_required"


# ── extension version: the server offers the latest and stores the installed one on each device ──
async def test_download_info_reports_latest_zip_version(app, tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    for v in ("1.0.0", "1.0.9", "1.0.10"):
        (dist / f"nexus-chrome-{v}.zip").write_bytes(b"zip")
    monkeypatch.setenv("NEXUS_PLATFORM_CHROME_DIST", str(dist))
    async with _client(app) as c:
        r = await c.get("/downloads/chrome/info")
        assert r.status_code == 200
        assert r.json()["version"] == "1.0.10" and r.json()["filename"] == "nexus-chrome-1.0.10.zip"
        monkeypatch.setenv("NEXUS_PLATFORM_CHROME_DIST", str(tmp_path / "vazio"))
        assert (await c.get("/downloads/chrome/info")).status_code == 404


async def test_client_version_is_recorded_on_pair_and_renewal(app):
    async with _client(app) as c:
        tok = _login(app, "a@x.com")["token"]
        code = (await _code(c, tok))["code"]
        r = await c.post("/ext/pair", json={"code": code, "client_version": "1.0.3"})
        out = r.json()
        dev = (await c.get("/ext/devices", headers=_h(tok))).json()
        assert dev[0]["client_version"] == "1.0.3"
        # renewal with a new version updates; without a version keeps; garbage is ignored
        await c.post("/ext/device-token", json={"device_token": out["device_token"], "client_version": "1.0.4"})
        assert (await c.get("/ext/devices", headers=_h(tok))).json()[0]["client_version"] == "1.0.4"
        await c.post("/ext/device-token", json={"device_token": out["device_token"]})
        assert (await c.get("/ext/devices", headers=_h(tok))).json()[0]["client_version"] == "1.0.4"
        await c.post("/ext/device-token", json={"device_token": out["device_token"], "client_version": "<script>"})
        assert (await c.get("/ext/devices", headers=_h(tok))).json()[0]["client_version"] == "1.0.4"
