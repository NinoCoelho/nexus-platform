# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 connector — OAuth custody (delegated), fake IdP/Graph via MockTransport."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from enterprise_fakes import (
    CLIENT_ID, GRAPH, IDP, SECRET, TID, bootstrap_master, client, install_transport,
    make_app, make_user,
)

REFRESH_1, REFRESH_2 = "refresh-token-one", "refresh-token-two"


class FakeM365Idp:
    """Authorization-code token endpoint + /me. Records every token request."""

    def __init__(self) -> None:
        self.requests: list[dict[str, str]] = []
        self.refresh_error: str | None = None
        self.grant_scope: str | None = None  # what the "user consented to" (default: echo nothing useful)
        self.issued = 0

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url)
        if url == f"{IDP}/{TID}/oauth2/v2.0/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.requests.append(form)
            if form["client_secret"] != SECRET:
                return httpx.Response(401, json={"error": "invalid_client"})
            if form["grant_type"] == "client_credentials":
                return httpx.Response(200, json={"access_token": "app-only", "expires_in": 3600})
            if form["grant_type"] == "refresh_token":
                if self.refresh_error:
                    return httpx.Response(400, json={"error": self.refresh_error, "error_description": "LEAK-ME"})
                if form["refresh_token"] != REFRESH_1:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                self.issued += 1
                return httpx.Response(200, json={
                    "access_token": f"access-{self.issued}", "refresh_token": REFRESH_2, "expires_in": 3600,
                })
            if form["grant_type"] == "authorization_code":
                if not form.get("code_verifier") or form["code"] != "good-code":
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json={
                    "access_token": "access-0", "refresh_token": REFRESH_1, "expires_in": 3600,
                    "scope": self.grant_scope or "Mail.Read offline_access",
                })
        if url.startswith(f"{GRAPH}/me"):
            return httpx.Response(200, json={"userPrincipalName": "ana@corp.com"})
        return None


async def _setup(tmp_path: Path):
    app = make_app(tmp_path)
    idp = FakeM365Idp()
    install_transport(app, idp.handle)
    master = await bootstrap_master(app)
    async with client(app, master) as m:
        r = await m.put("/admin/m365", json={
            "enabled": True, "tenant": TID, "client_id": CLIENT_ID, "client_secret": SECRET,
            "redirect_uri": "http://gw.test/m365/callback",
        })
        assert r.status_code == 200, r.text
        assert SECRET not in r.text and '"client_secret"' not in r.json()  # write-only
        assert r.json()["secret_configured"] is True
    # the fakes point the login host to IDP only for sharepoint; point m365 there too
    app.state.platform.enterprise.estore.set_setting("m365", {
        **app.state.platform.enterprise.estore.get_setting("m365"),
        "login_host": IDP, "graph_base": GRAPH,
    })
    p = app.state.platform
    p.store.create_plan("m365", "M365", None, 25, 0, 20, "pool", json.dumps({"can_m365": True}))
    return app, idp, master


async def _connect(app, token: str) -> httpx.Response:
    async with client(app, token) as c:
        r = await c.post("/m365/connect")
        assert r.status_code == 200, r.text
        q = {k: v[0] for k, v in parse_qs(urlparse(r.json()["url"]).query).items()}
        assert q["code_challenge_method"] == "S256"
        # write scopes are requested ONLY when the admin enabled writes
        assert ("Mail.Send" in q["scope"]) == app.state.platform.enterprise.m365_config().allow_write
        return await c.get("/m365/callback", params={"code": "good-code", "state": q["state"]})


async def test_connect_stores_encrypted_refresh_and_status(tmp_path: Path) -> None:
    app, idp, master = await _setup(tmp_path)
    user = await make_user(app, master, "ana@corp.com", "m365")
    cb = await _connect(app, user)
    assert cb.status_code == 302 and cb.headers["location"] == "/?m365=connected"
    async with client(app, user) as c:
        st = (await c.get("/m365/status")).json()
    assert st["connected"] is True and st["upn"] == "ana@corp.com" and st["allowed"] is True
    estore = app.state.platform.enterprise.estore
    row = estore.m365_get_token(estore._all("SELECT user_id FROM m365_tokens")[0]["user_id"])
    assert row and REFRESH_1 not in row["refresh_token_enc"]  # encrypted at rest


async def test_flag_required_and_state_single_use(tmp_path: Path) -> None:
    app, idp, master = await _setup(tmp_path)
    plain = await make_user(app, master, "bob@corp.com")  # default group: can_m365 false
    async with client(app, plain) as c:
        r = await c.post("/m365/connect")
        assert r.status_code == 403 and r.json()["code"] == "feature_disabled"
    user = await make_user(app, master, "ana@corp.com", "m365")
    async with client(app, user) as c:
        url = (await c.post("/m365/connect")).json()["url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        ok = await c.get("/m365/callback", params={"code": "good-code", "state": state})
        assert ok.headers["location"] == "/?m365=connected"
        replay = await c.get("/m365/callback", params={"code": "good-code", "state": state})
        assert "m365_error=state" in replay.headers["location"]
        forged = await c.get("/m365/callback", params={"code": "x", "state": "nope"})
        assert "m365_error=state" in forged.headers["location"]


async def test_refresh_rotates_and_caches_access_token(tmp_path: Path) -> None:
    app, idp, master = await _setup(tmp_path)
    user = await make_user(app, master, "ana@corp.com", "m365")
    await _connect(app, user)
    ent = app.state.platform.enterprise
    uid = ent.estore._all("SELECT user_id FROM m365_tokens")[0]["user_id"]
    ent.m365._access.clear()
    assert await ent.m365._access_token(uid) == "access-1"
    assert await ent.m365._access_token(uid) == "access-1"  # cached: no 2nd refresh
    assert idp.issued == 1
    assert ent.m365._dec(ent.estore.m365_get_token(uid)["refresh_token_enc"]) == REFRESH_2  # rotated


async def test_revoked_grant_disconnects_without_leaking_idp_text(tmp_path: Path) -> None:
    app, idp, master = await _setup(tmp_path)
    user = await make_user(app, master, "ana@corp.com", "m365")
    await _connect(app, user)
    ent = app.state.platform.enterprise
    uid = ent.estore._all("SELECT user_id FROM m365_tokens")[0]["user_id"]
    ent.m365._access.clear()
    idp.refresh_error = "invalid_grant"
    from nexus_platform_server.m365 import M365Error
    try:
        await ent.m365._access_token(uid)
        raise AssertionError("expected M365Error")
    except M365Error as exc:
        assert exc.code == "not_connected" and "LEAK-ME" not in exc.detail
    assert ent.estore.m365_get_token(uid) is None  # forced to reconsent


async def test_disabling_user_revokes_tokens_and_blocks_graph(tmp_path: Path) -> None:
    app, idp, master = await _setup(tmp_path)
    user = await make_user(app, master, "ana@corp.com", "m365")
    await _connect(app, user)
    ent = app.state.platform.enterprise
    uid = ent.estore._all("SELECT user_id FROM m365_tokens")[0]["user_id"]
    ent.estore.set_user_status(uid, "disabled")
    assert ent.estore.m365_get_token(uid) is None


async def test_disconnect_and_admin_check_and_write_scopes(tmp_path: Path) -> None:
    app, idp, master = await _setup(tmp_path)
    user = await make_user(app, master, "ana@corp.com", "m365")
    await _connect(app, user)
    async with client(app, user) as c:
        assert (await c.delete("/m365/connect")).json() == {"disconnected": True}
        assert (await c.get("/m365/status")).json()["connected"] is False
        assert (await c.get("/admin/m365")).status_code == 403  # master only
    async with client(app, master) as m:
        chk = (await m.post("/admin/m365/check")).json()
        assert chk["ok"] is True, chk
        await m.put("/admin/m365", json={"allow_write": True})
    async with client(app, user) as c:
        url = (await c.post("/m365/connect")).json()["url"]
    assert "Mail.Send" in parse_qs(urlparse(url).query)["scope"][0]


async def test_admin_check_wizard_checks_and_consent(tmp_path: Path) -> None:
    app, idp, master = await _setup(tmp_path)
    async with client(app, master) as m:
        r = (await m.post("/admin/m365/check")).json()
        by = {c["id"]: c for c in r["checks"]}
        assert by["config"]["status"] == "ok" and by["secret"]["status"] == "ok"
        assert by["consent"] == {"id": "consent", "status": "skip", "hint": "not_connected", "detail": ""}
        assert r["redirect_uri"].endswith("/m365/callback")
        assert "client_secret" not in str(r).lower()
    idp.grant_scope = " ".join(app.state.platform.enterprise.m365_config().scopes)
    await _connect(app, master)
    async with client(app, master) as m:
        by = {c["id"]: c for c in (await m.post("/admin/m365/check")).json()["checks"]}
        assert by["consent"]["status"] == "ok", by["consent"]
        # a pack turned on AFTER the admin connected needs a new consent -> named scopes
        await m.put("/admin/m365", json={"packs": ["teams"]})
        by = {c["id"]: c for c in (await m.post("/admin/m365/check")).json()["checks"]}
        assert by["consent"]["status"] == "fail" and by["consent"]["hint"] == "missing_consent"
        assert "ChannelMessage.Read.All" in by["consent"]["detail"]
