# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Phase 5 — OIDC login (Entra ID) with fake IdP/Graph (MockTransport)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from enterprise_fakes import (
    CLIENT_ID, SECRET, FakeDirectory, FakeIdp, bootstrap_master, client, exchange,
    install_transport, make_app, make_user, sso,
)


async def _setup(tmp_path: Path, **kw):
    app = make_app(tmp_path, **kw)
    idp = FakeIdp()
    directory = FakeDirectory()
    install_transport(app, idp.handle, directory.handle)
    master = await bootstrap_master(app)
    async with client(app, master) as m:
        r = await m.put("/admin/identity/oidc", json={"client_secret": SECRET})
        assert r.status_code == 200
    return app, idp, directory, master


async def test_oidc_status_flag_and_authorize_redirect(tmp_path: Path) -> None:
    app = make_app(tmp_path, oidc={"enabled": False})
    async with client(app) as c:
        assert (await c.get("/auth/oidc/status")).json()["enabled"] is False
        # disabled: login goes back to the SPA with an error, never to the IdP
        r = await c.get("/auth/oidc/login")
        assert "oidc_error=not_enabled" in r.headers["location"]
    app2, idp, _, _ = await _setup(tmp_path / "b")
    install_transport(app2, idp.handle)
    async with client(app2) as c:
        st = (await c.get("/auth/oidc/status")).json()
        assert st == {"enabled": True, "label": "Entrar com Microsoft"}
        r = await c.get("/auth/oidc/login")
        loc = urlparse(r.headers["location"])
        q = {k: v[0] for k, v in parse_qs(loc.query).items()}
        assert loc.path.endswith("/oauth2/v2.0/authorize")
        assert q["client_id"] == CLIENT_ID and q["code_challenge_method"] == "S256"
        assert q["redirect_uri"] == "http://gw.test/auth/oidc/callback"
        assert len(q["state"]) >= 24 and len(q["nonce"]) >= 24


async def test_oidc_happy_path_jit_provisioning_and_single_use_handoff(tmp_path: Path) -> None:
    app, idp, _, _ = await _setup(tmp_path)
    cb = await sso(app, idp)
    assert "oidc_code=" in cb.headers["location"], cb.headers["location"]
    # the platform JWT never appears in the URL
    assert "token" not in cb.headers["location"]
    ex = await exchange(app, cb)
    assert ex.status_code == 200
    body = ex.json()
    assert body["user"]["email"] == "ana@corp.com" and body["user"]["role"] == "user"
    async with client(app, body["token"]) as u:
        assert (await u.get("/auth/me")).json()["email"] == "ana@corp.com"
    # handoff is single-use
    ex2 = await exchange(app, cb)
    assert ex2.status_code == 401
    # the secret was sent to the IdP but never appears in responses
    assert SECRET not in cb.text and SECRET not in ex.text
    assert any(p.get("client_secret") == SECRET for p in idp.token_posts)
    # revocable session (invariant no. 10)
    async with client(app, body["token"]) as u:
        await u.post("/auth/logout")
        assert (await u.get("/auth/me")).status_code == 401


async def test_oidc_state_is_single_use_and_unknown_state_rejected(tmp_path: Path) -> None:
    app, idp, _, _ = await _setup(tmp_path)
    async with client(app) as c:
        r = await c.get("/auth/oidc/callback", params={"code": "x", "state": "nope"})
        assert "oidc_error=state" in r.headers["location"]
        # replay of the same state
        r = await c.get("/auth/oidc/login")
        q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
        idp.codes["c1"] = {"challenge": q["code_challenge"], "id_token": idp.id_token(q["nonce"])}
        ok = await c.get("/auth/oidc/callback", params={"code": "c1", "state": q["state"]})
        assert "oidc_code=" in ok.headers["location"]
        again = await c.get("/auth/oidc/callback", params={"code": "c1", "state": q["state"]})
        assert "oidc_error=state" in again.headers["location"]


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"bad_sig": True}, "token_invalid"),
        ({"tamper_nonce": True}, "token_invalid"),
        ({"exp": 1_000}, "token_expired"),
        ({"aud": "outro-app"}, "token_invalid"),
        ({"iss": "https://evil.test/x/v2.0"}, "token_invalid"),
        ({"tid": "99999999-2222-3333-4444-555555555555"}, "token_invalid"),
        ({"alg": "HS256"}, "token_invalid"),
        ({"nonce": None}, "token_invalid"),
        ({"preferred_username": "x@evil.com", "email": "x@evil.com"}, "domain"),
    ],
)
async def test_oidc_rejects_invalid_id_token(tmp_path: Path, kwargs: dict, error: str) -> None:
    app, idp, _, master = await _setup(tmp_path)
    cb = await sso(app, idp, **kwargs)
    assert f"oidc_error={error}" in cb.headers["location"], cb.headers["location"]
    async with client(app, master) as m:  # no account was created
        emails = {u["email"] for u in (await m.get("/admin/users")).json()}
    assert emails == {"root@corp.com"}


async def test_oidc_empty_allowed_domains_denies_everyone(tmp_path: Path) -> None:
    app, idp, _, _ = await _setup(tmp_path, oidc={"allowed_domains": []})
    cb = await sso(app, idp)
    assert "oidc_error=domain" in cb.headers["location"]


async def test_oidc_idp_code_exchange_failure_is_reported(tmp_path: Path) -> None:
    app, idp, _, _ = await _setup(tmp_path)
    async with client(app) as c:
        r = await c.get("/auth/oidc/login")
        q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
        cb = await c.get("/auth/oidc/callback", params={"code": "desconhecido", "state": q["state"]})
    assert "oidc_error=exchange" in cb.headers["location"]


async def test_oidc_no_auto_provision_blocks_unknown_user(tmp_path: Path) -> None:
    app, idp, _, _ = await _setup(tmp_path, oidc={"auto_provision": False})
    cb = await sso(app, idp)
    assert "oidc_error=not_provisioned" in cb.headers["location"]


async def test_oidc_links_existing_password_account_but_never_master(tmp_path: Path) -> None:
    app, idp, _, master = await _setup(tmp_path)
    await make_user(app, master, "ana@corp.com")  # account with a password (augments, does not replace)
    ex = await exchange(app, await sso(app, idp))
    assert ex.status_code == 200
    async with client(app) as c:  # a senha continua valendo
        r = await c.post("/auth/login", json={"email": "ana@corp.com", "password": "pw-user-123"})
        assert r.status_code == 200
    # master: does not link by email (default)
    cb = await sso(app, idp, oid="oid-root", preferred_username="root@corp.com", email="root@corp.com")
    assert "oidc_error=master_link" in cb.headers["location"]


async def test_oidc_group_mapping_sets_plan_and_kb_editor_and_demotes(tmp_path: Path) -> None:
    app, idp, directory, master = await _setup(tmp_path)
    g_plan, g_edit = "aaaaaaaa-0000-0000-0000-000000000001", "aaaaaaaa-0000-0000-0000-000000000002"
    async with client(app, master) as m:
        plan = (await m.post("/admin/plans", json={"name": "rh", "quota_monthly_usd": 5.0})).json()
        await m.put("/admin/identity/group-map",
                    json={"entra_group_id": g_plan, "label": "RH", "plan_id": plan["id"]})
        await m.put("/admin/identity/group-map",
                    json={"entra_group_id": g_edit.upper(), "label": "Editores", "grant_role": "kb-editor"})
    ex = await exchange(app, await sso(app, idp, groups=[g_plan, g_edit]))
    uid = ex.json()["user"]["id"]
    assert ex.json()["user"]["role"] == "kb-editor"
    async with client(app, master) as m:
        users = {u["id"]: u for u in (await m.get("/admin/users")).json()}
    assert users[uid]["group_id"] == plan["id"]
    # leaves the editors group in Entra → next login demotes (only what OIDC granted)
    await exchange(app, await sso(app, idp, groups=[g_plan]))
    async with client(app, master) as m:
        users = {u["id"]: u for u in (await m.get("/admin/users")).json()}
    assert users[uid]["role"] == "user"


async def test_oidc_manual_kb_editor_role_is_not_demoted_by_group_sync(tmp_path: Path) -> None:
    app, idp, _, master = await _setup(tmp_path)
    ex = await exchange(app, await sso(app, idp))
    uid = ex.json()["user"]["id"]
    async with client(app, master) as m:
        assert (await m.put(f"/admin/users/{uid}/role", json={"role": "kb-editor"})).status_code == 200
        # master cannot be changed through this route
        root = next(u for u in (await m.get("/admin/users")).json() if u["email"] == "root@corp.com")
        assert (await m.put(f"/admin/users/{root['id']}/role", json={"role": "user"})).status_code == 409
    await exchange(app, await sso(app, idp))
    async with client(app, master) as m:
        u = next(u for u in (await m.get("/admin/users")).json() if u["id"] == uid)
    assert u["role"] == "kb-editor"


async def test_oidc_directory_sync_disables_removed_user_and_revokes_sessions(tmp_path: Path) -> None:
    app, idp, directory, master = await _setup(tmp_path)
    directory.users["oid-user-1"] = {"enabled": True, "groups": []}
    ex = (await exchange(app, await sso(app, idp))).json()
    token, uid = ex["token"], ex["user"]["id"]
    async with client(app, master) as m:
        # transient error NEVER deactivates
        directory.fail_oids.add("oid-user-1")
        stats = (await m.post("/admin/identity/directory-sync")).json()
        assert stats["errors"] == 1 and stats["disabled"] == 0
        directory.fail_oids.clear()
        # removed from the directory → account disabled + sessions revoked
        del directory.users["oid-user-1"]
        stats = (await m.post("/admin/identity/directory-sync")).json()
        assert stats["disabled"] == 1
        assert next(u for u in (await m.get("/admin/users")).json() if u["id"] == uid)["status"] == "disabled"
    async with client(app, token) as u:
        assert (await u.get("/auth/me")).status_code == 401
    cb = await sso(app, idp)  # and cannot come back via SSO
    assert "oidc_error=disabled" in cb.headers["location"]
    # back in the directory → the job reactivates what it itself disabled
    directory.users["oid-user-1"] = {"enabled": True, "groups": []}
    async with client(app, master) as m:
        stats = (await m.post("/admin/identity/directory-sync")).json()
        assert stats["reactivated"] == 1
    assert "oidc_code=" in (await sso(app, idp)).headers["location"]


async def test_oidc_directory_sync_never_disables_master(tmp_path: Path) -> None:
    app, idp, directory, master = await _setup(tmp_path, oidc={"link_master": True})
    cb = await sso(app, idp, oid="oid-root", preferred_username="root@corp.com", email="root@corp.com")
    assert "oidc_code=" in cb.headers["location"]  # link_master ligado explicitamente
    async with client(app, master) as m:
        stats = (await m.post("/admin/identity/directory-sync")).json()
        assert stats["skipped_master"] == 1 and stats["disabled"] == 0
        assert (await m.get("/admin/users")).status_code == 200  # master segue ativo


async def test_oidc_admin_config_secret_is_write_only(tmp_path: Path) -> None:
    app = make_app(tmp_path, oidc={"enabled": False})
    master = await bootstrap_master(app)
    async with client(app, master) as m:
        view = (await m.put("/admin/identity/oidc", json={
            "enabled": True, "allowed_domains": ["corp.com", "filial.com"],
            "client_secret": SECRET,
        })).json()
        assert view["secret_configured"] is True and view["enabled"] is True
        assert view["allowed_domains"] == ["corp.com", "filial.com"]
        for url in ("/admin/identity", "/admin/credentials/service"):
            assert SECRET not in (await m.get(url)).text
        assert SECRET not in str(view)
    # only master configures
    user = await make_user(app, master, "joe@corp.com")
    async with client(app, user) as u:
        assert (await u.put("/admin/identity/oidc", json={"enabled": False})).status_code == 403
        assert (await u.get("/admin/identity")).status_code == 403


async def test_oidc_without_secret_configured_fails_closed(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    idp = FakeIdp()
    install_transport(app, idp.handle)
    cb = await sso(app, idp)
    assert "oidc_error=config" in cb.headers["location"]


# --- /admin/identity/oidc/check (onboarding assistant) -------------------------


def _graph_list(status: int = 200):
    import httpx

    from enterprise_fakes import GRAPH

    def _h(request: httpx.Request):
        url = str(request.url)
        if url.startswith(f"{GRAPH}/users?") or url.startswith(f"{GRAPH}/groups?"):
            return httpx.Response(status, json={"value": []})
        return None

    return _h


def _by_id(body: dict) -> dict:
    return {c["id"]: c for c in body["checks"]}


async def test_oidc_check_all_ok_and_never_leaks_secret(tmp_path: Path) -> None:
    app, idp, directory, master = await _setup(tmp_path)
    install_transport(app, idp.handle, _graph_list(), directory.handle)
    async with client(app, master) as m:
        await m.put("/admin/identity/oidc", json={"redirect_uri": "https://gw.test/auth/oidc/callback"})
        r = await m.post("/admin/identity/oidc/check", headers={"origin": "https://gw.test"})
    assert r.status_code == 200 and SECRET not in r.text and "graph-app-token" not in r.text
    c = _by_id(r.json())
    assert {k: v["status"] for k, v in c.items()} == {
        "config": "warn", "tenant": "ok", "secret": "ok", "graph": "ok", "redirect": "ok",
    }  # the fake's client_id is not a GUID → warn
    assert r.json()["can_enable"] is True


async def test_oidc_check_bad_secret_and_missing_consent(tmp_path: Path) -> None:
    import httpx

    from enterprise_fakes import IDP, TID

    app, idp, directory, master = await _setup(tmp_path)

    def bad_secret(request: httpx.Request):
        if str(request.url) == f"{IDP}/{TID}/oauth2/v2.0/token":
            return httpx.Response(401, json={"error_description": "AADSTS7000215: Invalid client secret"})
        return None

    install_transport(app, bad_secret, idp.handle)
    async with client(app, master) as m:
        body = (await m.post("/admin/identity/oidc/check")).json()
    c = _by_id(body)
    assert c["secret"]["status"] == "fail" and c["secret"]["hint"] == "bad_secret"
    assert c["graph"]["status"] == "skip" and body["can_enable"] is False

    install_transport(app, idp.handle, _graph_list(403))
    async with client(app, master) as m:
        c = _by_id((await m.post("/admin/identity/oidc/check")).json())
    assert c["graph"]["status"] == "warn" and "User.Read.All" in c["graph"]["detail"]


async def test_oidc_check_config_failures_and_master_only(tmp_path: Path) -> None:
    app, idp, _, master = await _setup(tmp_path)
    install_transport(app, idp.handle)
    async with client(app, master) as m:
        await m.put("/admin/identity/oidc", json={"tenant": "common"})
        c = _by_id((await m.post("/admin/identity/oidc/check")).json())
    assert c["config"]["hint"] == "tenant_invalid" and c["tenant"]["status"] == "skip"
    user = await make_user(app, master, "u@corp.com")
    async with client(app, user) as u:
        assert (await u.post("/admin/identity/oidc/check")).status_code == 403
    async with client(app) as anon:
        assert (await anon.post("/admin/identity/oidc/check")).status_code == 401


async def test_oidc_group_lookup_failure_keeps_groups_and_role(tmp_path: Path) -> None:
    """More groups than fit in the token: Graph tells which. Graph failing is not "in no group"."""
    app, idp = make_app(tmp_path), FakeIdp()
    answer: dict[str, Any] = {"status": 200, "groups": ["g-edit"]}

    def graph(request: httpx.Request) -> httpx.Response | None:
        if not request.url.path.endswith("/getMemberObjects"):
            return None
        return httpx.Response(answer["status"], headers={"retry-after": "0"}, json={"value": answer["groups"]})

    install_transport(app, graph, idp.handle)
    master = await bootstrap_master(app)
    async with client(app, master) as m:
        await m.put("/admin/identity/oidc", json={"client_secret": SECRET})
    ent = app.state.platform.enterprise
    ent.estore.list_group_map = lambda: [{"entra_group_id": "g-edit", "plan_id": None, "grant_role": "kb-editor"}]

    async def login(email: str = "ana@corp.com") -> dict[str, Any]:
        cb = await sso(app, idp, oid=email, sub=email, preferred_username=email, email=email,
                       _claim_names={"groups": "src1"})
        user = (await exchange(app, cb)).json()["user"]
        return {"role": user["role"], "groups": ent.estore.get_identity(user["id"])["groups"]}

    editor = {"role": "kb-editor", "groups": ["g-edit"]}
    assert await login() == editor
    answer["status"] = 503
    assert await login() == editor
    assert await login("new@corp.com") == {"role": "user", "groups": []}  # nothing known, nothing granted
    answer.update(status=200, groups=[])
    assert await login() == {"role": "user", "groups": []}  # a real answer still takes the role away
