# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Google connector — several accounts per user, OAuth custody, admin config."""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from enterprise_fakes import client, make_user
from google_fakes import ANA, WORK, connect, setup_google, uid_of
from nexus_platform_server.google import GoogleError

OK = "/?google=connected"


async def _status(app, token: str) -> dict:
    async with client(app, token) as c:
        return (await c.get("/google/status")).json()


async def test_two_accounts_connect_and_one_disconnects(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)
    user = await make_user(app, master, "ana@corp.com", "google")
    assert await connect(app, fake, user, ANA) == OK
    assert await connect(app, fake, user, WORK) == OK
    st = await _status(app, user)
    assert [(a["email"], a["is_default"], a["workspace"], a["missing"]) for a in st["accounts"]] == [
        ("ana@gmail.com", True, False, []), ("ana@corp.com", False, True, [])]
    uid, ent = uid_of(app, "ana@corp.com"), app.state.platform.enterprise
    assert all("rt" not in a["refresh_token_enc"][:3] and "|" not in a["refresh_token_enc"]
               for a in ent.estore.google_accounts(uid))  # encrypted at rest
    async with client(app, user) as c:
        assert (await c.delete(f"/google/accounts/{ANA['sub']}")).json() == {"disconnected": True}
        assert (await c.delete(f"/google/accounts/{ANA['sub']}")).json() == {"disconnected": False}
    left = (await _status(app, user))["accounts"]
    assert [(a["email"], a["is_default"]) for a in left] == [("ana@corp.com", True)]  # default moved on
    assert len(fake.revoked) == 1 and fake.revoked[0].endswith("|ana@gmail.com")
    assert (await ent.google.access_token(uid, WORK["sub"])).endswith("|ana@corp.com")


async def test_consent_url_and_scopes_follow_the_admin_config(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)

    async def asked(body: dict | None = None) -> dict[str, str]:
        async with client(app, master) as m:
            url = (await m.post("/google/connect", json=body or {})).json()["url"]
        return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}

    q = await asked()
    assert q["code_challenge_method"] == "S256" and q["access_type"] == "offline"
    assert q["prompt"] == "consent select_account" and "include_granted_scopes" not in q
    names = {s.rsplit("/", 1)[-1] for s in q["scope"].split()}
    assert names == {"openid", "email", "profile", "gmail.readonly", "calendar.readonly", "drive.readonly"}
    async with client(app, master) as m:
        await m.put("/admin/google", json={"allow_write": True, "packs": ["tasks", "nope"]})
    names = {s.rsplit("/", 1)[-1] for s in (await asked())["scope"].split()}
    assert {"gmail.modify", "calendar.events", "drive", "tasks"} <= names
    assert not {"gmail.readonly", "drive.readonly", "tasks.readonly"} & names
    assert "https://mail.google.com/" not in (await asked())["scope"]
    # reconnecting a known account goes straight to it
    await connect(app, fake, master, ANA)
    q = await asked({"account": "ANA@gmail.com"})
    assert q["prompt"] == "consent" and q["login_hint"] == "ANA@gmail.com"


async def test_callback_is_bound_to_state_and_browser(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)
    async with client(app, master) as attacker, client(app) as victim:
        async def link() -> str:
            r = await attacker.post("/google/connect")
            cookie = r.headers["set-cookie"].lower()
            assert "httponly" in cookie and "samesite=lax" in cookie and "path=/google" in cookie
            fake.asked = parse_qs(urlparse(r.json()["url"]).query)["scope"][0]
            return parse_qs(urlparse(r.json()["url"]).query)["state"][0]

        params = {"code": "code-ana@gmail.com", "state": await link()}
        # the consent link opened in somebody else's browser: refused, and the state is burnt
        r = await victim.get("/google/callback", params=params)
        assert r.headers["location"] == "/?google_error=wrong_browser"
        r = await attacker.get("/google/callback", params=params)
        assert r.headers["location"] == "/?google_error=state"
        params["state"] = await link()
        assert (await attacker.get("/google/callback", params=params)).headers["location"] == OK
        assert (await attacker.get("/google/callback", params=params)).headers["location"] == "/?google_error=state"
        r = await attacker.get("/google/callback", params={"error": "access_denied"})
        assert r.headers["location"] == "/?google_error=idp_denied"


async def test_cookie_is_secure_on_https(tmp_path: Path) -> None:
    app, _fake, master = await setup_google(tmp_path, redirect_uri="https://nexus.example.com/google/callback")
    async with client(app, master) as m:
        assert "secure" in (await m.post("/google/connect")).headers["set-cookie"].lower()


async def test_flag_and_account_limit(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path, max_accounts_per_user=1)
    plain = await make_user(app, master, "bob@corp.com")
    async with client(app, plain) as c:
        r = await c.post("/google/connect")
        assert r.status_code == 403 and r.json()["code"] == "feature_disabled"
        assert (await c.get("/google/status")).json()["allowed"] is False
        assert (await c.get("/admin/google")).status_code == 403
    user = await make_user(app, master, "ana@corp.com", "google")
    assert await connect(app, fake, user, ANA) == OK
    async with client(app, user) as c:
        r = await c.post("/google/connect")
        assert r.status_code == 409 and r.json()["code"] == "google_too_many_accounts"
    # reconnecting is allowed at the limit, but picking another account at Google is not
    assert await connect(app, fake, user, ANA, account="ana@gmail.com") == OK
    assert await connect(app, fake, user, WORK, account="ana@gmail.com") == "/?google_error=too_many_accounts"
    assert len((await _status(app, user))["accounts"]) == 1


async def test_partial_consent_is_visible_and_none_is_refused(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)
    fake.granted = "openid email https://www.googleapis.com/auth/gmail.readonly"
    assert await connect(app, fake, master, ANA) == OK
    assert (await _status(app, master))["accounts"][0]["missing"] == ["calendar.readonly", "drive.readonly"]
    fake.granted = "openid email profile"
    assert await connect(app, fake, master, WORK) == "/?google_error=nothing_granted"
    fake.granted, fake.omit_refresh = None, True
    assert await connect(app, fake, master, WORK) == "/?google_error=no_refresh_token"


async def test_same_google_account_on_two_users_is_not_revoked_for_the_other(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)
    ana = await make_user(app, master, "ana@corp.com", "google")
    bob = await make_user(app, master, "bob@corp.com", "google")
    await connect(app, fake, ana, WORK)
    await connect(app, fake, bob, WORK)
    async with client(app, ana) as c:
        await c.delete(f"/google/accounts/{WORK['sub']}")
    assert fake.revoked == []
    ent = app.state.platform.enterprise
    assert await ent.google.access_token(uid_of(app, "bob@corp.com"), WORK["sub"])
    async with client(app, bob) as c:
        await c.delete(f"/google/accounts/{WORK['sub']}")
    assert len(fake.revoked) == 1  # the last holder does revoke


async def test_access_token_is_cached_refreshed_once_and_rotated(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)
    await connect(app, fake, master, ANA)
    g, uid = app.state.platform.enterprise.google, uid_of(app, "root@corp.com")
    g._access.clear()
    fake.rotate_to = "rotated|ana@gmail.com"
    before = len(fake.token_posts)
    tokens = await asyncio.gather(*(g.access_token(uid, ANA["sub"]) for _ in range(5)))
    assert len(set(tokens)) == 1 and len(fake.token_posts) == before + 1
    row = app.state.platform.enterprise.estore.google_get_account(uid, ANA["sub"])
    assert g._dec(row["refresh_token_enc"]) == "rotated|ana@gmail.com"


async def test_dead_grant_marks_only_that_account(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)
    await connect(app, fake, master, ANA)
    await connect(app, fake, master, WORK)
    ent, uid = app.state.platform.enterprise, uid_of(app, "root@corp.com")
    old = ent.estore.google_get_account(uid, ANA["sub"])["refresh_token_enc"]
    fake.dead.add(ent.google._dec(old))
    ent.google._access.clear()
    with pytest.raises(GoogleError) as err:
        await ent.google.access_token(uid, ANA["sub"])
    assert err.value.code == "not_connected" and "LEAK-ME" not in err.value.detail
    assert [(a["email"], a["state"], a["is_default"]) for a in (await _status(app, master))["accounts"]] == [
        ("ana@gmail.com", "reconnect", True), ("ana@corp.com", "ok", False)]
    assert await ent.google.access_token(uid, WORK["sub"])
    # reconnect revives it; a late failure of the OLD token must not undo that
    ent.estore._exec("INSERT INTO google_poll VALUES(?,?,?,?,?)", (uid, ANA["sub"], "mail", "{}", "x"))
    assert await connect(app, fake, master, ANA, account="ana@gmail.com") == OK
    assert ent.estore._all("SELECT * FROM google_poll") == []  # polling restarts from "now"
    assert ent.estore.google_mark_reconnect(uid, ANA["sub"], old) is False
    assert (await _status(app, master))["accounts"][0]["state"] == "ok"


async def test_default_account_can_be_changed(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)
    await connect(app, fake, master, ANA)
    await connect(app, fake, master, WORK)
    async with client(app, master) as m:
        r = await m.put("/google/default", json={"id": WORK["sub"]})
        assert [a["email"] for a in r.json()["accounts"] if a["is_default"]] == ["ana@corp.com"]
        assert (await m.put("/google/default", json={"id": "nope"})).status_code == 404
    assert [a["is_default"] for a in (await _status(app, master))["accounts"]] == [True, False]


async def test_disabling_the_user_removes_everything(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)
    user = await make_user(app, master, "ana@corp.com", "google")
    await connect(app, fake, user, ANA)
    ent, uid = app.state.platform.enterprise, uid_of(app, "ana@corp.com")
    for table, values in (("google_wants", (uid, "[]", "x")), ("google_poll", (uid, "1001", "mail", "{}", "x"))):
        ent.estore._exec(f"INSERT INTO {table} VALUES({','.join('?' * len(values))})", values)
    async with client(app, user) as c:
        await c.post("/google/connect")  # leaves a pending state
    ent.estore.set_user_status(uid, "disabled")
    for table in ("google_accounts", "google_states", "google_wants", "google_poll"):
        assert ent.estore._all(f"SELECT * FROM {table} WHERE user_id=?", (uid,)) == [], table
    with pytest.raises(GoogleError) as err:  # even the cached access token is unusable
        await ent.google.access_token(uid, ANA["sub"])
    assert err.value.code == "user_inactive"


async def test_deleting_the_user_covers_every_google_table(tmp_path: Path) -> None:
    app, _fake, _master = await setup_google(tmp_path)
    store = app.state.platform.store
    tables = {r[0] for r in store._conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'google_%'")}
    assert tables and tables <= {t for t, _col in store._USER_OWNED}


async def test_admin_check_and_shared_secret_guard(tmp_path: Path) -> None:
    app, fake, master = await setup_google(tmp_path)
    async with client(app, master) as m:
        async def checks() -> dict[str, dict]:
            r = await m.post("/admin/google/check")
            assert "LEAK-ME" not in r.text
            return {c["id"]: c for c in r.json()["checks"]} | {"can_enable": r.json()["can_enable"]}

        by = await checks()
        assert by["secret"]["status"] == "ok" and by["consent"]["hint"] == "not_connected"
        assert by["redirect"]["hint"] == "redirect_http" and not by["can_enable"]
        await connect(app, fake, master, ANA)
        await m.put("/admin/google", json={"redirect_uri": "https://nexus.example.com/google/callback"})
        assert (await checks())["can_enable"]
        assert (await checks())["consent"]["status"] == "ok"
        await m.put("/admin/google", json={"packs": ["people"], "client_secret": "wrong"})
        by = await checks()
        assert by["secret"] == {"id": "secret", "status": "fail", "hint": "client_refused", "detail": ""}
        assert by["consent"]["hint"] == "missing_consent" and "contacts.readonly" in by["consent"]["detail"]
        assert not by["can_enable"]
        r = await m.put("/admin/google", json={"client_secret_credential": "m365-client-secret", "client_secret": "x"})
        assert r.status_code == 409 and r.json()["code"] == "google_shared_secret"
        r = await m.get("/admin/google", headers={"origin": "https://nexus.example.com"})
        assert r.json()["redirect_uri_suggested"] == "https://nexus.example.com/google/callback"
