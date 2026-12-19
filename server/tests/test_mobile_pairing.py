# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Pareamento do app iOS por QR: senha confirmada na web → QR (URL+código) → token de dispositivo."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlparse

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


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform", bridge_tools=["page"]))
    p = app.state.platform
    p.auth.create_user("a@x.com", "pw123456", role="master", plan_id=None)
    p.auth.create_user("b@x.com", "pw123456", role="user", plan_id=None)
    return app


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _h(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


def _login(app, email: str) -> str:
    return app.state.platform.auth.login(email, "pw123456", user_agent="pytest")["token"]


async def _ticket(c, tok: str) -> str:
    r = await c.post("/ext/reauth", json={"password": "pw123456"}, headers=_h(tok))
    assert r.status_code == 200, r.text
    return r.json()["ticket"]


async def _qr(c, tok: str, **kw) -> dict:
    r = await c.post("/mobile/pair-code", json={"ticket": await _ticket(c, tok)}, headers=_h(tok) | kw)
    assert r.status_code == 200, r.text
    return r.json()


def _parts(qr: str) -> tuple[str, str]:
    u = urlparse(qr)
    assert u.scheme == "nexusplatform-mobile" and u.netloc == "pair"
    q = parse_qs(u.query)
    return q["server"][0], q["code"][0]


async def _pair(c, app, email="a@x.com") -> dict:
    tok = _login(app, email)
    _, code = _parts((await _qr(c, tok))["qr"])
    r = await c.post("/mobile/pair", json={"code": code, "name": "iPhone do Nino", "client_version": "1.0"})
    assert r.status_code == 200, r.text
    return r.json()


async def test_pair_code_needs_password_confirmation(app):
    async with _client(app) as c:
        tok = _login(app, "a@x.com")
        r = await c.post("/mobile/pair-code", json={"ticket": ""}, headers=_h(tok))
        assert r.status_code == 403 and r.json()["code"] == "reauth_required"
        r = await c.post("/mobile/pair-code", json={"ticket": "inventado"}, headers=_h(tok))
        assert r.status_code == 403
        # sem login nenhum
        assert (await c.post("/mobile/pair-code", json={"ticket": "x"})).status_code == 401


async def test_qr_embeds_public_url_and_code(app):
    app.state.platform.config.public_url = "https://nino-max.bonito-halosaur.ts.net/"
    async with _client(app) as c:
        out = await _qr(c, _login(app, "a@x.com"))
    server, code = _parts(out["qr"])
    assert server == "https://nino-max.bonito-halosaur.ts.net"  # sem barra final
    assert len(code.replace("-", "")) == 8 and code == out["code"]


async def test_qr_falls_back_to_request_origin(app):
    async with _client(app) as c:
        out = await _qr(c, _login(app, "a@x.com"), **{"x-forwarded-proto": "https", "x-forwarded-host": "n.ts.net"})
    assert _parts(out["qr"])[0] == "https://n.ts.net"


async def test_pair_issues_device_and_short_jwt(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        assert out["device_token"] and out["token"] and out["user"]["email"] == "a@x.com"
        # o JWT funciona na API; o token de dispositivo NÃO é credencial da API
        assert (await c.get("/auth/me", headers=_h(out["token"]))).status_code == 200
        assert (await c.get("/auth/me", headers=_h(out["device_token"]))).status_code == 401
        devs = (await c.get("/mobile/devices", headers=_h(out["token"]))).json()
        assert [(d["name"], d["kind"], d["client_version"]) for d in devs] == [("iPhone do Nino", "ios", "1.0")]


async def test_code_is_single_use_and_errors_are_uniform(app):
    async with _client(app) as c:
        tok = _login(app, "a@x.com")
        _, code = _parts((await _qr(c, tok))["qr"])
        assert (await c.post("/mobile/pair", json={"code": code})).status_code == 200
        again = await c.post("/mobile/pair", json={"code": code})
        wrong = await c.post("/mobile/pair", json={"code": "ZZZZ-ZZZZ"})
        short = await c.post("/mobile/pair", json={"code": "abc"})
        for r in (again, wrong, short):
            assert r.status_code == 400 and r.json()["code"] == "pair_code_invalid"


async def test_device_token_renews_then_revocation_cuts_it(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        r = await c.post("/mobile/device-token", json={"device_token": out["device_token"], "client_version": "1.1"})
        assert r.status_code == 200 and r.json()["token"] != out["token"]
        did = out["device_id"]
        assert (await c.delete(f"/mobile/devices/{did}", headers=_h(out["token"]))).status_code == 200
        r = await c.post("/mobile/device-token", json={"device_token": out["device_token"]})
        assert r.status_code == 401 and r.json()["code"] == "device_revoked"


async def test_unpair_revokes_own_device(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        assert (await c.post("/mobile/unpair", json={"device_token": out["device_token"]})).status_code == 200
        r = await c.post("/mobile/device-token", json={"device_token": out["device_token"]})
        assert r.status_code == 401


async def test_user_b_cannot_revoke_a_device(app):
    async with _client(app) as c:
        out = await _pair(c, app, "a@x.com")
        tok_b = _login(app, "b@x.com")
        r = await c.delete(f"/mobile/devices/{out['device_id']}", headers=_h(tok_b))
        assert r.status_code == 404
        assert (await c.get("/mobile/devices", headers=_h(tok_b))).json() == []


async def test_kinds_do_not_cross(app):
    """Token do iPhone não renova a extensão e vice-versa; chrome e ios têm códigos separados."""
    async with _client(app) as c:
        ios = await _pair(c, app)
        r = await c.post("/ext/device-token", json={"device_token": ios["device_token"]})
        assert r.status_code == 401
        tok = _login(app, "a@x.com")
        chrome_code = (await c.post("/ext/pair-code", json={"ticket": await _ticket(c, tok)}, headers=_h(tok))).json()["code"]
        r = await c.post("/mobile/pair", json={"code": chrome_code})  # código do Chrome no endpoint iOS
        assert r.status_code == 400
        r = await c.post("/mobile/device-token", json={"device_token": "nada"})
        assert r.status_code == 401


async def test_pair_rate_limit(app):
    async with _client(app) as c:
        codes = [(await c.post("/mobile/pair", json={"code": "AAAA-AAAA"})).status_code for _ in range(7)]
    assert codes[:5] == [400] * 5 and 429 in codes[5:]
