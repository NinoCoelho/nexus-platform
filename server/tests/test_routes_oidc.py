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
