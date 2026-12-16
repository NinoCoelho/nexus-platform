"""Pareamento da extensão Chrome: código curto → token de dispositivo → JWT curto."""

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
    yield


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
    code = (await c.post("/ext/pair-code", headers=_h(tok))).json()["code"]
    r = await c.post("/ext/pair", json={"code": code, "name": "Chrome do trabalho"})
    assert r.status_code == 200, r.text
    return r.json()


async def test_pair_code_requires_auth(app):
    async with _client(app) as c:
        assert (await c.post("/ext/pair-code")).status_code == 401


async def test_code_format_and_active_limit(app):
    tok = _login(app, "a@x.com")["token"]
    async with _client(app) as c:
        codes = []
        for _ in range(rx.PAIR_MAX_ACTIVE):
            r = await c.post("/ext/pair-code", headers=_h(tok))
            assert r.status_code == 200
            codes.append(r.json()["code"])
        assert all(len(x) == 9 and x[4] == "-" for x in codes)
        assert not any(ch in "".join(codes) for ch in "01OI")
        over = await c.post("/ext/pair-code", headers=_h(tok))
        assert over.status_code == 429
        assert over.json()["code"] == "pair_codes_limit"


async def test_pair_happy_path_and_secret_not_stored(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        assert out["device_token"] and out["token"] and out["user"]["email"] == "a@x.com"
        # o JWT curto devolvido funciona na API de extensão
        assert (await c.get("/ext/ping?client=p", headers=_h(out["token"]))).status_code == 200
    # o banco guarda só o hash do token de dispositivo
    rows = app.state.platform.store._conn.execute("SELECT token_hash, kind FROM devices").fetchall()
    assert [r["kind"] for r in rows] == ["chrome"]
    assert out["device_token"] not in rows[0]["token_hash"]


async def test_code_is_single_use_and_errors_are_uniform(app):
    tok = _login(app, "a@x.com")["token"]
    async with _client(app) as c:
        code = (await c.post("/ext/pair-code", headers=_h(tok))).json()["code"]
        assert (await c.post("/ext/pair", json={"code": code})).status_code == 200
        reused = await c.post("/ext/pair", json={"code": code})
        wrong = await c.post("/ext/pair", json={"code": "ZZZZ-ZZZZ"})
        junk = await c.post("/ext/pair", json={"code": "x"})
        for r in (reused, wrong, junk):
            assert r.status_code == 400
            assert r.json()["code"] == "pair_code_invalid"
        # aceita minúsculas e sem hífen
        code2 = (await c.post("/ext/pair-code", headers=_h(tok))).json()["code"]
        assert (await c.post("/ext/pair", json={"code": code2.lower().replace("-", "")})).status_code == 200


async def test_expired_code_is_refused(app):
    tok = _login(app, "a@x.com")["token"]
    async with _client(app) as c:
        code = (await c.post("/ext/pair-code", headers=_h(tok))).json()["code"]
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
        # "Sair" na extensão revoga o dispositivo
        assert (await c.post("/ext/unpair", json={"device_token": out["device_token"]})).status_code == 200
        again = await c.post("/ext/device-token", json={"device_token": out["device_token"]})
        assert again.status_code == 401 and again.json()["code"] == "device_revoked"
        assert (await c.post("/ext/device-token", json={"device_token": "lixo"})).status_code == 401


async def test_device_token_is_not_a_general_api_credential(app):
    """O segredo longo só troca por JWT: usado como Bearer não autentica nada."""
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
        assert la[0]["name"] == "Chrome do trabalho"
        # B não revoga o dispositivo de A (404 — sem vazar existência)
        r = await c.delete(f"/ext/devices/{a['device_id']}", headers=_h(tb))
        assert r.status_code == 404
        assert (await c.post("/ext/device-token", json={"device_token": a["device_token"]})).status_code == 200
        # A revoga o próprio pela web → a extensão perde o acesso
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
    """O token da extensão não abre o relay do satélite nem o endpoint do app satélite."""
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
    """Sem override, o pacote vem de <raiz do repo>/chrome/dist (já apontou um nível acima)."""
    monkeypatch.delenv("NEXUS_PLATFORM_CHROME_DIST", raising=False)
    d = rx.chrome_dist_dir()
    assert d.name == "dist" and d.parent.name == "chrome"
    assert (d.parent / "manifest.json").is_file()
