# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Route-level contract of ``/auth/oidc/*`` (routes_oidc.py).

``test_enterprise_oidc.py`` covers the flow end to end (JIT provisioning, group
mapping, directory sync, token validation). This file pins what only the HTTP
layer decides: which error code each malformed callback maps to, that every
redirect is uncacheable, and the exact shape of a failed exchange.
"""

from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from enterprise_fakes import (
    SECRET, FakeDirectory, FakeIdp, bootstrap_master, client, exchange, install_transport,
    make_app, sso,
)


async def _enabled(tmp_path: Path):
    app = make_app(tmp_path)
    idp = FakeIdp()
    directory = FakeDirectory()
    install_transport(app, idp.handle, directory.handle)
    master = await bootstrap_master(app)
    async with client(app, master) as m:
        assert (await m.put("/admin/identity/oidc", json={"client_secret": SECRET})).status_code == 200
    return app, idp, directory, master


async def test_callback_idp_error_param_is_idp_denied_and_never_calls_the_idp(tmp_path: Path) -> None:
    app, idp, _, _ = await _enabled(tmp_path)
    async with client(app) as c:
        login = await c.get("/auth/oidc/login")
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        # the IdP reports a refusal; even with a plausible code+state the route must stop there
        r = await c.get(
            "/auth/oidc/callback",
            params={"error": "access_denied", "code": "c1", "state": state},
        )
    assert r.status_code == 302
    assert r.headers["location"] == "/?oidc_error=idp_denied"
    assert idp.token_posts == []  # no code was ever redeemed


@pytest.mark.parametrize(
    "params",
    [{}, {"code": "c1"}, {"state": "s1"}, {"code": "", "state": "s1"}, {"code": "c1", "state": ""}],
)
async def test_callback_missing_code_or_state_is_a_state_error(tmp_path: Path, params: dict) -> None:
    app, idp, _, _ = await _enabled(tmp_path)
    async with client(app) as c:
        r = await c.get("/auth/oidc/callback", params=params)
    assert r.status_code == 302
    assert r.headers["location"] == "/?oidc_error=state"
    assert idp.token_posts == []


async def test_every_redirect_is_no_store(tmp_path: Path) -> None:
    """The login URL, the callback and its error redirects carry one-shot secrets: never cache."""
    app, idp, _, _ = await _enabled(tmp_path)
    async with client(app) as c:
        login = await c.get("/auth/oidc/login")
        assert login.headers["cache-control"] == "no-store"
        denied = await c.get("/auth/oidc/callback", params={"error": "access_denied"})
        assert denied.headers["cache-control"] == "no-store"
        bad_state = await c.get("/auth/oidc/callback", params={"code": "x", "state": "nope"})
        assert bad_state.headers["cache-control"] == "no-store"
    ok = await sso(app, idp)
    assert "oidc_code=" in ok.headers["location"]
    assert ok.headers["cache-control"] == "no-store"
    off = make_app(tmp_path / "off", oidc={"enabled": False})
    async with client(off) as c:
        disabled = await c.get("/auth/oidc/login")
    assert "oidc_error=not_enabled" in disabled.headers["location"]
    assert disabled.headers["cache-control"] == "no-store"


async def test_exchange_unknown_code_is_a_401_problem_with_a_stable_shape(tmp_path: Path) -> None:
    app, _, _, _ = await _enabled(tmp_path)
    async with client(app) as c:
        r = await c.post("/auth/oidc/exchange", json={"code": "never-issued"})
    assert r.status_code == 401
    assert r.json() == {
        "detail": "oidc exchange failed: handoff",
        "code": "oidc_exchange_failed",
        "params": {},
    }


@pytest.mark.parametrize("body", [{}, {"code": None}, {"other": "x"}])
async def test_exchange_rejects_a_malformed_body(tmp_path: Path, body: dict) -> None:
    app, _, _, _ = await _enabled(tmp_path)
    async with client(app) as c:
        r = await c.post("/auth/oidc/exchange", json=body)
    assert r.status_code == 422


async def test_exchange_for_an_account_disabled_after_the_callback_is_403_and_burns_the_code(
    tmp_path: Path,
) -> None:
    app, idp, directory, master = await _enabled(tmp_path)
    directory.users["oid-user-1"] = {"enabled": True, "groups": []}
    cb = await sso(app, idp)
    assert "oidc_code=" in cb.headers["location"]
    # the user leaves the directory between the callback and the SPA's exchange
    del directory.users["oid-user-1"]
    async with client(app, master) as m:
        assert (await m.post("/admin/identity/directory-sync")).json()["disabled"] == 1
    r = await exchange(app, cb)
    assert r.status_code == 403
    assert r.json()["code"] == "oidc_exchange_failed"
    assert r.json()["detail"] == "oidc exchange failed: disabled"
    assert "token" not in r.json()
    # the code was consumed even though it was refused: it cannot be retried
    again = await exchange(app, cb)
    assert again.status_code == 401
    assert again.json()["detail"] == "oidc exchange failed: handoff"


# --- iOS app: ASWebAuthenticationSession return + device token -------------------


async def _mobile_sso(app, idp, **claims):
    async with client(app) as c:
        r = await c.get("/auth/oidc/login", params={"client": "ios"})
        assert r.status_code == 302, r.text
        q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
        code = f"code-{len(idp.codes)}"
        idp.codes[code] = {
            "challenge": q["code_challenge"],
            "id_token": idp.id_token(q["nonce"], **claims),
        }
        return await c.get("/auth/oidc/callback", params={"code": code, "state": q["state"]})


async def test_mobile_login_returns_to_the_app_scheme_and_exchange_issues_a_device(
    tmp_path: Path,
) -> None:
    app, idp, directory, _ = await _enabled(tmp_path)
    directory.users["oid-user-1"] = {"enabled": True, "groups": []}
    cb = await _mobile_sso(app, idp)
    assert cb.status_code == 302
    loc = cb.headers["location"]
    assert loc.startswith("nexusplatform-mobile://oidc?code=")
    assert cb.headers["cache-control"] == "no-store"
    code = parse_qs(urlparse(loc).query)["code"][0]
    async with client(app) as c:
        r = await c.post(
            "/auth/oidc/mobile-exchange",
            json={"code": code, "name": "iPhone do Nino", "client_version": "1.0"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["device_token"] and body["token"] and body["user"]["email"]
        # the device token renews the session like a QR-paired one
        again = await c.post("/mobile/device-token", json={"device_token": body["device_token"]})
        assert again.status_code == 200
        # the handoff is single use
        reuse = await c.post("/auth/oidc/mobile-exchange", json={"code": code})
        assert reuse.status_code == 401
        assert reuse.json()["detail"] == "oidc exchange failed: handoff"


async def test_mobile_idp_denial_returns_to_the_app_with_an_error(tmp_path: Path) -> None:
    app, _, _, _ = await _enabled(tmp_path)
    async with client(app) as c:
        login = await c.get("/auth/oidc/login", params={"client": "ios"})
        state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
        r = await c.get("/auth/oidc/callback", params={"error": "access_denied", "state": state})
    assert r.headers["location"] == "nexusplatform-mobile://oidc?error=idp_denied"


async def test_web_login_still_returns_to_the_web(tmp_path: Path) -> None:
    app, idp, directory, _ = await _enabled(tmp_path)
    directory.users["oid-user-1"] = {"enabled": True, "groups": []}
    cb = await sso(app, idp)
    assert cb.headers["location"].startswith("/?oidc_code=")


# --- step-up before pairing a device (accounts without a usable password) --------


async def _reauth(app, idp, token: str, **claims):
    async with client(app, token) as c:
        begin = await c.post("/ext/reauth/oidc")
        assert begin.status_code == 200, begin.text
        q = {k: v[0] for k, v in parse_qs(urlparse(begin.json()["url"]).query).items()}
        assert q["prompt"] == "login"
        flow = begin.json()["flow_id"]
        assert (await c.post(f"/ext/reauth/oidc/{flow}")).json() == {"status": "pending"}
    code = f"code-{len(idp.codes)}"
    idp.codes[code] = {"challenge": q["code_challenge"], "id_token": idp.id_token(q["nonce"], **claims)}
    async with client(app) as c:
        cb = await c.get("/auth/oidc/callback", params={"code": code, "state": q["state"]})
    assert cb.status_code == 200
    async with client(app, token) as c:
        return await c.post(f"/ext/reauth/oidc/{flow}")


async def _sso_token(app, idp, directory) -> str:
    directory.users["oid-user-1"] = {"enabled": True, "groups": []}
    return (await exchange(app, await sso(app, idp))).json()["token"]


async def test_entra_reauth_issues_a_pairing_ticket(tmp_path: Path) -> None:
    app, idp, directory, _ = await _enabled(tmp_path)
    token = await _sso_token(app, idp, directory)
    async with client(app, token) as c:
        assert (await c.get("/ext/reauth/methods")).json()["oidc"] is True
    r = await _reauth(app, idp, token, auth_time=int(time.time()))
    assert r.status_code == 200, r.text
    async with client(app, token) as c:
        pair = await c.post("/mobile/pair-code", json={"ticket": r.json()["ticket"]})
    assert pair.status_code == 200, pair.text


@pytest.mark.parametrize(
    ("claims", "error"),
    [
        ({"auth_time": None}, "reauth_no_auth_time"),
        ({"auth_time": int(time.time()) - 3600}, "reauth_not_fresh"),
        ({"auth_time": int(time.time()), "oid": "oid-someone-else"}, "reauth_identity_mismatch"),
    ],
)
async def test_entra_reauth_refuses_without_a_fresh_sign_in_of_the_same_person(
    tmp_path: Path, claims: dict, error: str
) -> None:
    app, idp, directory, _ = await _enabled(tmp_path)
    token = await _sso_token(app, idp, directory)
    r = await _reauth(app, idp, token, **claims)
    assert r.status_code == 403
    assert r.json()["detail"] == f"reauthentication failed: {error}"


async def test_entra_reauth_needs_a_linked_identity(tmp_path: Path) -> None:
    app, _, _, master = await _enabled(tmp_path)
    async with client(app, master) as c:
        assert (await c.get("/ext/reauth/methods")).json()["oidc"] is False
        assert (await c.post("/ext/reauth/oidc")).status_code == 400
