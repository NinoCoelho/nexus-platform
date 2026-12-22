# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Route-level contract of ``/mobile/*`` (routes_mobile.py).

``test_mobile_pairing.py`` covers the happy path (QR, pairing, renewal, unpair, cross-user
revoke, kinds, rate limit). This file pins the rest of the HTTP layer: auth on every
protected route, ticket binding, active-code cap, expiry, disabled users, validation (422),
input sanitising, the stable error shape and that no secret leaks in responses or the DB.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from conftest import make_config
from nexus_platform_server import routes_extension as rx
from nexus_platform_server.app import create_app
from nexus_platform_server.security import sha256_hex


@pytest.fixture(autouse=True)
def _reset_state():
    rx._attempts.clear()
    rx._global_attempts.clear()
    rx._reauth.clear()
    yield
    rx._reauth.clear()


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform"))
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


async def _code(c, tok: str, ticket: str | None = None) -> dict:
    ticket = ticket or await _ticket(c, tok)
    r = await c.post("/mobile/pair-code", json={"ticket": ticket}, headers=_h(tok))
    assert r.status_code == 200, r.text
    return r.json()


async def _pair(c, app, email="a@x.com", **body) -> dict:
    out = await _code(c, _login(app, email))
    r = await c.post("/mobile/pair", json={"code": out["code"], **body})
    assert r.status_code == 200, r.text
    return r.json()


def _db(app) -> sqlite3.Connection:
    return app.state.platform.store._conn


def _assert_problem(r, status: int, code: str) -> None:
    assert r.status_code == status, r.text
    assert r.json()["code"] == code
    assert isinstance(r.json().get("detail"), str) and r.json()["detail"]


# ---- auth on every protected route ------------------------------------------------------

async def test_protected_routes_require_a_login(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        assert (await c.get("/mobile/devices")).status_code == 401
        assert (await c.delete(f"/mobile/devices/{out['device_id']}")).status_code == 401
        assert (await c.post("/mobile/pair-code", json={"ticket": "x"})).status_code == 401
        # garbage bearer is no better than no bearer
        bad = _h("not-a-token")
        assert (await c.get("/mobile/devices", headers=bad)).status_code == 401
        # and the unauthenticated delete did not revoke anything
        r = await c.post("/mobile/device-token", json={"device_token": out["device_token"]})
        assert r.status_code == 200


async def test_device_token_is_not_a_bearer_for_the_mobile_management_routes(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        r = await c.get("/mobile/devices", headers=_h(out["device_token"]))
        assert r.status_code == 401


# ---- reauth ticket binding --------------------------------------------------------------

async def test_ticket_is_bound_to_the_user_and_session(app):
    async with _client(app) as c:
        tok_a = _login(app, "a@x.com")
        tok_b = _login(app, "b@x.com")
        ticket_a = await _ticket(c, tok_a)
        # another user cannot use A's ticket
        r = await c.post("/mobile/pair-code", json={"ticket": ticket_a}, headers=_h(tok_b))
        _assert_problem(r, 403, "reauth_required")
        # nor can another session of the same user
        tok_a2 = _login(app, "a@x.com")
        r = await c.post("/mobile/pair-code", json={"ticket": ticket_a}, headers=_h(tok_a2))
        _assert_problem(r, 403, "reauth_required")
        # the owner session still can
        assert (await c.post("/mobile/pair-code", json={"ticket": ticket_a}, headers=_h(tok_a))).status_code == 200


async def test_expired_ticket_is_rejected(app):
    async with _client(app) as c:
        tok = _login(app, "a@x.com")
        ticket = await _ticket(c, tok)
        key = sha256_hex(ticket)
        uid, sid, _ = rx._reauth[key]
        rx._reauth[key] = (uid, sid, 0.0)
        r = await c.post("/mobile/pair-code", json={"ticket": ticket}, headers=_h(tok))
        _assert_problem(r, 403, "reauth_required")


async def test_ticket_is_reusable_for_another_code(app):
    """"Generate another" does not ask for the password again (within the ticket TTL)."""
    async with _client(app) as c:
        tok = _login(app, "a@x.com")
        ticket = await _ticket(c, tok)
        first = await _code(c, tok, ticket)
        second = await _code(c, tok, ticket)
        assert first["code"] != second["code"]


async def test_missing_ticket_field_defaults_to_reauth_required(app):
    async with _client(app) as c:
        r = await c.post("/mobile/pair-code", json={}, headers=_h(_login(app, "a@x.com")))
        _assert_problem(r, 403, "reauth_required")


# ---- pair-code ----------------------------------------------------------------------------

async def test_pair_code_response_shape_and_ttl(app):
    async with _client(app) as c:
        out = await _code(c, _login(app, "a@x.com"))
    assert set(out) == {"qr", "code", "expires_at"}
    head, tail = out["code"].split("-")
    assert len(head) == len(tail) == 4
    alphabet = set(rx._CODE_ALPHABET)
    assert set(head + tail) <= alphabet  # no 0/O/1/I lookalikes
    assert out["expires_at"] > "2000"


async def test_active_code_cap_returns_429_with_stable_code(app):
    async with _client(app) as c:
        tok = _login(app, "a@x.com")
        ticket = await _ticket(c, tok)
        for _ in range(rx.PAIR_MAX_ACTIVE):
            await _code(c, tok, ticket)
        r = await c.post("/mobile/pair-code", json={"ticket": ticket}, headers=_h(tok))
        _assert_problem(r, 429, "pair_codes_limit")
        # the cap is per user: B is unaffected
        tok_b = _login(app, "b@x.com")
        assert (await _code(c, tok_b))["code"]


async def test_consumed_code_frees_a_slot_of_the_cap(app):
    async with _client(app) as c:
        tok = _login(app, "a@x.com")
        ticket = await _ticket(c, tok)
        codes = [await _code(c, tok, ticket) for _ in range(rx.PAIR_MAX_ACTIVE)]
        assert (await c.post("/mobile/pair", json={"code": codes[0]["code"]})).status_code == 200
        assert (await c.post("/mobile/pair-code", json={"ticket": ticket}, headers=_h(tok))).status_code == 200


async def test_qr_prefers_public_url_over_spoofed_forwarded_headers(app):
    app.state.platform.config.public_url = "https://real.example"
    async with _client(app) as c:
        tok = _login(app, "a@x.com")
        r = await c.post(
            "/mobile/pair-code",
            json={"ticket": await _ticket(c, tok)},
            headers=_h(tok) | {"x-forwarded-host": "evil.test", "x-forwarded-proto": "http", "host": "evil.test"},
        )
    qr = r.json()["qr"]
    assert "evil.test" not in qr
    assert parse_qs(urlparse(qr).query)["server"] == ["https://real.example"]


async def test_qr_url_encodes_server_and_code(app):
    app.state.platform.config.public_url = "https://h.example:8443/base"
    async with _client(app) as c:
        out = await _code(c, _login(app, "a@x.com"))
    assert out["qr"] == (
        f"nexusplatform-mobile://pair?server=https%3A%2F%2Fh.example%3A8443%2Fbase&code={out['code']}"
    )


async def test_only_the_code_hash_is_stored(app):
    async with _client(app) as c:
        out = await _code(c, _login(app, "a@x.com"))
    raw = out["code"].replace("-", "")
    rows = _db(app).execute("SELECT * FROM pairing_codes").fetchall()
    assert len(rows) == 1 and rows[0]["kind"] == "ios"
    assert rows[0]["code_hash"] == sha256_hex(raw)
    assert raw not in "".join(str(v) for v in dict(rows[0]).values())


# ---- pair ---------------------------------------------------------------------------------

@pytest.mark.parametrize("body", [{}, {"name": "x"}, {"code": None}, {"code": 123}, {"code": ["A"]}])
async def test_pair_validation_is_422(app, body):
    async with _client(app) as c:
        r = await c.post("/mobile/pair", json=body)
    assert r.status_code == 422


async def test_pair_rejects_non_json_body(app):
    async with _client(app) as c:
        r = await c.post("/mobile/pair", content=b"code=AAAA-AAAA", headers={"content-type": "text/plain"})
    assert r.status_code == 422


@pytest.mark.parametrize("variant", [str.lower, lambda s: s.replace("-", ""), lambda s: f"  {s}  ", lambda s: s.replace("-", " - ")])
async def test_pair_normalises_the_typed_code(app, variant):
    async with _client(app) as c:
        out = await _code(c, _login(app, "a@x.com"))
        r = await c.post("/mobile/pair", json={"code": variant(out["code"])})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("code", ["", "----", "AAAA-AAA", "AAAA-AAAAA", "ABCD-EFGH"])
async def test_pair_bad_codes_all_share_one_error_body(app, code):
    async with _client(app) as c:
        r = await c.post("/mobile/pair", json={"code": code})
    _assert_problem(r, 400, "pair_code_invalid")
    assert r.json()["detail"] == "invalid pairing code"


async def test_expired_code_is_indistinguishable_from_a_wrong_one(app):
    async with _client(app) as c:
        out = await _code(c, _login(app, "a@x.com"))
        _db(app).execute("UPDATE pairing_codes SET expires_at = '2000-01-01T00:00:00+00:00'")
        _db(app).commit()
        r = await c.post("/mobile/pair", json={"code": out["code"]})
        wrong = await c.post("/mobile/pair", json={"code": "ZZZZ-ZZZZ"})
    _assert_problem(r, 400, "pair_code_invalid")
    assert r.json() == wrong.json()


async def test_code_of_a_disabled_user_is_rejected(app):
    async with _client(app) as c:
        out = await _code(c, _login(app, "b@x.com"))
        _db(app).execute("UPDATE users SET status = 'disabled' WHERE email = 'b@x.com'")
        _db(app).commit()
        r = await c.post("/mobile/pair", json={"code": out["code"]})
        _assert_problem(r, 400, "pair_code_invalid")
        assert _db(app).execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 0


async def test_pair_response_shape_and_secret_storage(app):
    async with _client(app) as c:
        out = await _pair(c, app, name="Phone")
    assert set(out) == {"device_id", "device_token", "token", "expires_at", "user"}
    assert out["device_id"].startswith("dev-")
    assert out["device_token"] != out["token"]
    assert not any("password" in k or "hash" in k for k in out["user"])
    row = _db(app).execute("SELECT * FROM devices WHERE device_id = ?", (out["device_id"],)).fetchone()
    assert row["token_hash"] == sha256_hex(out["device_token"])
    assert out["device_token"] not in "".join(str(v) for v in dict(row).values())
    assert row["kind"] == "ios" and row["expires_at"] is None


@pytest.mark.parametrize(
    "name, expected",
    [(None, "iPhone"), ("", "iPhone"), ("   ", "iPhone"), ("  Meu  ", "Meu"), ("x" * 100, "x" * 60)],
)
async def test_device_name_is_defaulted_trimmed_and_capped(app, name, expected):
    async with _client(app) as c:
        out = await _pair(c, app, name=name)
        devs = (await c.get("/mobile/devices", headers=_h(out["token"]))).json()
    assert devs[0]["name"] == expected


@pytest.mark.parametrize(
    "version, expected",
    [("1.2.3", "1.2.3"), ("1.0", "1.0"), ("<script>", None), ("1.2.3.4.5.6.7.8.9.1.2.3.4.5.6.7.8.9", None), (None, None), ("", None)],
)
async def test_client_version_is_sanitised(app, version, expected):
    async with _client(app) as c:
        out = await _pair(c, app, client_version=version)
        devs = (await c.get("/mobile/devices", headers=_h(out["token"]))).json()
    assert devs[0]["client_version"] == expected


async def test_pair_is_rate_limited_before_looking_at_the_code(app):
    async with _client(app) as c:
        out = await _code(c, _login(app, "a@x.com"))
        for _ in range(rx._PAIR_MAX_PER_WINDOW):
            await c.post("/mobile/pair", json={"code": "AAAA-AAAA"})
        r = await c.post("/mobile/pair", json={"code": out["code"]})
        _assert_problem(r, 429, "pair_rate_limited")
        # the valid code was not burnt by the throttled attempt
        rx._attempts.clear()
        assert (await c.post("/mobile/pair", json={"code": out["code"]})).status_code == 200


# ---- device-token / unpair ------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/mobile/device-token", "/mobile/unpair"])
async def test_device_token_routes_validate_body(app, path):
    async with _client(app) as c:
        assert (await c.post(path, json={})).status_code == 422
        assert (await c.post(path, json={"device_token": 5})).status_code == 422


@pytest.mark.parametrize("path", ["/mobile/device-token", "/mobile/unpair"])
@pytest.mark.parametrize("token", ["", "nope"])
async def test_unknown_or_empty_device_token_is_device_revoked(app, path, token):
    async with _client(app) as c:
        r = await c.post(path, json={"device_token": token})
    _assert_problem(r, 401, "device_revoked")


async def test_renewal_returns_a_working_session_for_the_owner(app):
    async with _client(app) as c:
        out = await _pair(c, app, "b@x.com")
        r = await c.post("/mobile/device-token", json={"device_token": out["device_token"], "client_version": "2.0"})
        assert r.status_code == 200
        body = r.json()
        assert body["user"]["email"] == "b@x.com" and "device_token" not in body
        assert (await c.get("/auth/me", headers=_h(body["token"]))).json()["email"] == "b@x.com"
        devs = (await c.get("/mobile/devices", headers=_h(body["token"]))).json()
        assert devs[0]["client_version"] == "2.0"


async def test_renewal_fails_for_a_disabled_user(app):
    async with _client(app) as c:
        out = await _pair(c, app, "b@x.com")
        _db(app).execute("UPDATE users SET status = 'disabled' WHERE email = 'b@x.com'")
        _db(app).commit()
        r = await c.post("/mobile/device-token", json={"device_token": out["device_token"]})
    _assert_problem(r, 401, "device_revoked")


async def test_unpair_response_and_idempotence(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        r = await c.post("/mobile/unpair", json={"device_token": out["device_token"]})
        assert r.status_code == 200 and r.json() == {"ok": True}
        again = await c.post("/mobile/unpair", json={"device_token": out["device_token"]})
        _assert_problem(again, 401, "device_revoked")
        assert (await c.get("/mobile/devices", headers=_h(out["token"]))).json() == []


async def test_unpair_only_touches_the_presented_device(app):
    async with _client(app) as c:
        one = await _pair(c, app)
        two = await _pair(c, app)
        await c.post("/mobile/unpair", json={"device_token": one["device_token"]})
        ids = [d["device_id"] for d in (await c.get("/mobile/devices", headers=_h(two["token"]))).json()]
    assert ids == [two["device_id"]]


# ---- devices list / revoke -------------------------------------------------------------------

async def test_device_list_never_exposes_secrets_and_is_scoped_to_the_user(app):
    async with _client(app) as c:
        a = await _pair(c, app, "a@x.com")
        b = await _pair(c, app, "b@x.com")
        da = (await c.get("/mobile/devices", headers=_h(a["token"]))).json()
        db_ = (await c.get("/mobile/devices", headers=_h(b["token"]))).json()
    assert [d["device_id"] for d in da] == [a["device_id"]]
    assert [d["device_id"] for d in db_] == [b["device_id"]]
    blob = str(da) + str(db_)
    for secret in (a["device_token"], b["device_token"], sha256_hex(a["device_token"])):
        assert secret not in blob
    assert not any("token" in k for d in da for k in d)


async def test_chrome_devices_are_not_listed_or_revocable_as_mobile(app):
    async with _client(app) as c:
        tok = _login(app, "a@x.com")
        chrome = (await c.post("/ext/pair-code", json={"ticket": await _ticket(c, tok)}, headers=_h(tok))).json()
        paired = await c.post("/ext/pair", json={"code": chrome["code"]})
        assert paired.status_code == 200, paired.text
        did = paired.json()["device_id"]
        assert (await c.get("/mobile/devices", headers=_h(tok))).json() == []
        _assert_problem(await c.delete(f"/mobile/devices/{did}", headers=_h(tok)), 404, "device_not_found")


async def test_revoke_unknown_and_foreign_devices_share_one_404_body(app):
    async with _client(app) as c:
        out = await _pair(c, app, "a@x.com")
        tok_b = _login(app, "b@x.com")
        foreign = await c.delete(f"/mobile/devices/{out['device_id']}", headers=_h(tok_b))
        unknown = await c.delete("/mobile/devices/dev-doesnotexist", headers=_h(tok_b))
        _assert_problem(foreign, 404, "device_not_found")
        assert foreign.json() == unknown.json()
        # the foreign attempt did not revoke A's device
        r = await c.post("/mobile/device-token", json={"device_token": out["device_token"]})
        assert r.status_code == 200


async def test_revoke_is_not_repeatable_and_returns_ok(app):
    async with _client(app) as c:
        out = await _pair(c, app)
        r = await c.delete(f"/mobile/devices/{out['device_id']}", headers=_h(out["token"]))
        assert r.status_code == 200 and r.json() == {"ok": True}
        _assert_problem(
            await c.delete(f"/mobile/devices/{out['device_id']}", headers=_h(out["token"])), 404, "device_not_found"
        )
