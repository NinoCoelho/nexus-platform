# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared folders: create/grant/revoke ACL, uniform 404, overlay, audit, /api/internal guard."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from conftest import make_config
from nexus_platform_server import shared_folders as SF
from nexus_platform_server.app import create_app


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform"))
    p = app.state.platform
    p.store.create_plan("ctrl", "Controladoria", None, 25, 0, 20, "pool", json.dumps({}))
    p.store.create_plan("ops", "Ops", None, 25, 0, 20, "pool", json.dumps({}))
    p.auth.create_user("m@x.com", "pw123456", role="master", plan_id=None)
    p.auth.create_user("c@x.com", "pw123456", role="user", plan_id="ctrl")
    p.auth.create_user("g@x.com", "pw123456", role="user", plan_id="ops")
    p.auth.create_user("z@x.com", "pw123456", role="user", plan_id="ops")
    return app


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _h(app, email: str) -> dict:
    tok = app.state.platform.auth.login(email, "pw123456", user_agent="pytest")["token"]
    return {"Authorization": f"Bearer {tok}"}


def _uid(app, email: str) -> str:
    return next(u["id"] for u in app.state.platform.store.list_users() if u["email"] == email)


async def _create(c, app, email="c@x.com", name="Status Report") -> str:
    r = await c.post("/api/shared-folders", json={"name": name}, headers=_h(app, email))
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def test_owner_creates_and_dir_lives_outside_homes(app) -> None:
    async with _client(app) as c:
        fid = await _create(c, app)
    p = app.state.platform
    d = SF.folder_dir(p.config.data_dir, fid)
    assert d.is_dir() and p.config.users_dir not in d.parents
    mine = p.store.shared_folders_for_user(p.store.get_user(_uid(app, "c@x.com")))
    assert [(f["name"], f["role"]) for f in mine] == [("Status Report", "manager")]


async def test_no_access_is_a_uniform_404(app) -> None:
    async with _client(app) as c:
        fid = await _create(c, app)
        missing = await c.get("/api/shared-folders/doesnotexist", headers=_h(app, "g@x.com"))
        denied = await c.get(f"/api/shared-folders/{fid}", headers=_h(app, "g@x.com"))
        assert missing.status_code == denied.status_code == 404
        assert missing.json() == denied.json()
        assert (await c.get("/api/shared-folders", headers=_h(app, "g@x.com"))).json() == []


async def test_group_and_user_grants_best_role_wins(app) -> None:
    async with _client(app) as c:
        fid = await _create(c, app)
        h = _h(app, "c@x.com")
        r = await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                        json={"subject_type": "group", "subject_id": "ops", "role": "reader"})
        assert r.status_code == 200
        r = await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                        json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "editor"})
        assert r.status_code == 200
        g = (await c.get("/api/shared-folders", headers=_h(app, "g@x.com"))).json()
        z = (await c.get("/api/shared-folders", headers=_h(app, "z@x.com"))).json()
        assert g[0]["role"] == "editor" and z[0]["role"] == "reader"


async def test_only_managers_change_grants_and_validation(app) -> None:
    async with _client(app) as c:
        fid = await _create(c, app)
        h = _h(app, "c@x.com")
        await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                    json={"subject_type": "*", "subject_id": "*", "role": "reader"})
        body = {"subject_type": "group", "subject_id": "ops", "role": "editor"}
        denied = await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "g@x.com"), json=body)
        assert denied.status_code == 403
        for bad in ({"subject_type": "group", "subject_id": "nope", "role": "editor"},
                    {"subject_type": "user", "subject_id": "nope", "role": "editor"},
                    {"subject_type": "group", "subject_id": "ops", "role": "root"},
                    {"subject_type": "weird", "subject_id": "x", "role": "reader"}):
            assert (await c.put(f"/api/shared-folders/{fid}/grants", headers=h, json=bad)).status_code == 422
        # a manager grant delegates management
        await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "manager"})
        ok = await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "g@x.com"), json=body)
        assert ok.status_code == 200


async def test_revoke_removes_access_and_overlay(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        fid = await _create(c, app)
        h = _h(app, "c@x.com")
        await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                    json={"subject_type": "group", "subject_id": "ops", "role": "editor"})
        user = p.store.get_user(_uid(app, "g@x.com"))
        assert SF.mount_overlay(p.config.data_dir, p.store, user)["Status Report"]["role"] == "editor"
        r = await c.delete(f"/api/shared-folders/{fid}/grants/group/ops", headers=h)
        assert r.status_code == 200
        assert SF.mount_overlay(p.config.data_dir, p.store, user) == {}


async def test_duplicate_and_invalid_names(app) -> None:
    async with _client(app) as c:
        await _create(c, app)
        h = _h(app, "g@x.com")
        assert (await c.post("/api/shared-folders", json={"name": "status report"}, headers=h)).status_code == 409
        for bad in ("../x", "a/b", ".hidden", "x" * 80):
            assert (await c.post("/api/shared-folders", json={"name": bad}, headers=h)).status_code in (422,)


async def test_delete_needs_owner_and_typed_name_and_audit_survives(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        fid = await _create(c, app)
        h = _h(app, "c@x.com")
        await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "manager"})
        assert (await c.delete(f"/api/shared-folders/{fid}?confirm=Status Report",
                               headers=_h(app, "g@x.com"))).status_code == 403
        assert (await c.delete(f"/api/shared-folders/{fid}", headers=h)).status_code == 422
        assert (await c.delete(f"/api/shared-folders/{fid}?confirm=Status Report", headers=h)).status_code == 200
    assert not SF.folder_dir(p.config.data_dir, fid).exists()
    actions = [a["action"] for a in p.store.list_shared_audit(fid)]
    assert {"create", "grant", "delete_started", "delete"} <= set(actions)
    with pytest.raises(Exception):
        p.store._conn.execute("DELETE FROM shared_folder_audit")


async def test_disabled_user_gets_no_mounts(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        fid = await _create(c, app)
        await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                    json={"subject_type": "*", "subject_id": "*", "role": "reader"})
    user = dict(p.store.get_user(_uid(app, "g@x.com")))
    assert SF.mount_overlay(p.config.data_dir, p.store, user)
    user["status"] = "disabled"
    assert SF.mount_overlay(p.config.data_dir, p.store, user) == {}


async def test_internal_worker_routes_are_not_reachable_through_the_proxy(app) -> None:
    async with _client(app) as c:
        for path in ("/api/internal/shared-mounts", "/api/Internal/connections", "/api/%69nternal/shared-mounts"):
            r = await c.put(path, json={"mounts": {"x": {"path": "/", "role": "editor"}}},
                            headers=_h(app, "c@x.com"))
            assert r.status_code == 404, path


