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


# --- phase 2: access requests + inbox -----------------------------------------


async def _req(c, app, email, name="Status Report", role="editor", note=""):
    return await c.post("/api/shared-access-requests", headers=_h(app, email),
                        json={"name": name, "role": role, "note": note})


async def test_request_answer_is_uniform_and_only_real_folders_notify(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        await _create(c, app)
        real = await _req(c, app, "g@x.com")
        fake = await _req(c, app, "g@x.com", name="Nope")
        assert real.status_code == fake.status_code == 200 and real.json() == fake.json()
        owner = p.store.inbox_list(_uid(app, "c@x.com"))
        assert len(owner) == 1 and owner[0]["kind"] == "shared_access_request"
        assert p.store.inbox_list(_uid(app, "g@x.com")) == []
        # a repeat does not re-notify
        await _req(c, app, "g@x.com")
        assert len(p.store.inbox_list(_uid(app, "c@x.com"))) == 1


async def test_approve_grants_access_and_notifies_requester(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        await _create(c, app)
        await _req(c, app, "g@x.com", note="weekly status")
        incoming = (await c.get("/api/shared-access-requests", headers=_h(app, "c@x.com"))).json()
        assert incoming[0]["requester_email"] == "g@x.com" and incoming[0]["folder_name"] == "Status Report"
        assert (await c.get("/api/shared-access-requests", headers=_h(app, "z@x.com"))).json() == []
        rid = incoming[0]["id"]
        # a non-manager cannot decide, and learns nothing
        assert (await c.post(f"/api/shared-access-requests/{rid}/decide", headers=_h(app, "z@x.com"),
                             json={"approve": True})).status_code == 404
        ok = await c.post(f"/api/shared-access-requests/{rid}/decide", headers=_h(app, "c@x.com"),
                          json={"approve": True, "role": "reader"})
        assert ok.json()["role"] == "reader"
        mine = (await c.get("/api/shared-folders", headers=_h(app, "g@x.com"))).json()
        assert mine[0]["role"] == "reader"
        assert [i["kind"] for i in p.store.inbox_list(_uid(app, "g@x.com"))] == ["shared_access_decision"]
        # single decision
        again = await c.post(f"/api/shared-access-requests/{rid}/decide", headers=_h(app, "c@x.com"),
                             json={"approve": False})
        assert again.status_code == 409


async def test_deny_creates_no_grant(app) -> None:
    async with _client(app) as c:
        await _create(c, app)
        await _req(c, app, "g@x.com")
        rid = (await c.get("/api/shared-access-requests", headers=_h(app, "c@x.com"))).json()[0]["id"]
        await c.post(f"/api/shared-access-requests/{rid}/decide", headers=_h(app, "c@x.com"), json={"approve": False})
        assert (await c.get("/api/shared-folders", headers=_h(app, "g@x.com"))).json() == []
        mine = (await c.get("/api/shared-access-requests?scope=mine&status=denied", headers=_h(app, "g@x.com"))).json()
        assert len(mine) == 1


async def test_request_for_role_already_held_is_a_noop(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        fid = await _create(c, app)
        await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                    json={"subject_type": "group", "subject_id": "ops", "role": "editor"})
        r = await _req(c, app, "g@x.com", role="reader")
        assert r.json()["status"] == "already_has_access"
        assert p.store.inbox_list(_uid(app, "c@x.com")) == []


async def test_inbox_list_and_mark_read_are_per_user(app) -> None:
    async with _client(app) as c:
        await _create(c, app)
        await _req(c, app, "g@x.com")
        inbox = (await c.get("/api/inbox", headers=_h(app, "c@x.com"))).json()
        assert inbox["unread"] == 1
        nid = inbox["items"][0]["id"]
        other = await c.post("/api/inbox/read", headers=_h(app, "g@x.com"), json={"ids": [nid]})
        assert other.json()["marked"] == 0  # not their row
        mine = await c.post("/api/inbox/read", headers=_h(app, "c@x.com"), json={"ids": [nid]})
        assert mine.json()["marked"] == 1
        assert (await c.get("/api/inbox?unread=true", headers=_h(app, "c@x.com"))).json()["items"] == []


async def test_push_failure_never_breaks_the_request(app) -> None:
    class Boom:
        enabled = True

        async def send(self, *a, **k):
            raise RuntimeError("apns down")

    app.state.platform.push_sender = Boom()
    async with _client(app) as c:
        await _create(c, app)
        assert (await _req(c, app, "g@x.com")).status_code == 200


async def test_worker_endpoints_use_the_owner_of_the_instance_token(app) -> None:
    from types import SimpleNamespace

    p = app.state.platform
    p.supervisor.get_by_token = lambda tok: (
        SimpleNamespace(user_id=_uid(app, "g@x.com")) if tok == "tok-g" else None)
    async with _client(app) as c:
        fid = await _create(c, app)
        h = {"Authorization": "Bearer tok-g"}
        assert (await c.post("/internal/shared/list")).status_code == 401
        assert (await c.post("/internal/shared/list", headers={"Authorization": "Bearer x"})).status_code == 401
        assert (await c.post("/internal/shared/list", headers=h)).json()["folders"] == []
        r = await c.post("/internal/shared/request-access", headers=h,
                         json={"name": "Status Report", "role": "editor", "note": "need it"})
        assert r.json()["ok"] is True
        assert p.store.inbox_list(_uid(app, "c@x.com"))[0]["actor_id"] == _uid(app, "g@x.com")
        await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "editor"})
        listed = (await c.post("/internal/shared/list", headers=h)).json()["folders"]
        assert listed == [{"name": "Status Report", "role": "editor", "path": "Shared/Status Report"}]


# --- phase 3: assignment -------------------------------------------------------


def _as_worker(app, email: str, tok: str) -> dict:
    from types import SimpleNamespace

    p = app.state.platform
    prev = getattr(p.supervisor, "get_by_token", None)
    mapping = getattr(p.supervisor, "_t", {})
    mapping[tok] = _uid(app, email)
    p.supervisor._t = mapping
    p.supervisor.get_by_token = lambda t: SimpleNamespace(user_id=mapping[t]) if t in mapping else None
    return {"Authorization": f"Bearer {tok}"}


async def _assign(c, h, path, who, *, dry=False, grant=False):
    return (await c.post("/internal/shared/assign", headers=h, json={
        "kind": "kanban_card", "path": path, "item_id": "k1", "title": "Close books",
        "assignees": who, "dry_run": dry, "grant": grant, "due": "2026-12-30"})).json()


async def test_assign_requires_shared_folder_and_editor_access(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        fid = await _create(c, app)
        hc = _as_worker(app, "c@x.com", "tok-c")
        path = "Shared/Status Report/board.md"
        # not editor yet -> refused with a hint, nothing notified
        r = await _assign(c, hc, path, ["g@x.com"])
        assert r["results"][0]["status"] == "no_access" and "grant_access" in r["results"][0]["message"]
        assert p.store.inbox_list(_uid(app, "g@x.com")) == []
        # private board
        r = await _assign(c, hc, "notes/b.md", ["g@x.com"], dry=True)
        assert r["results"][0]["status"] == "not_shared"
        # unknown user and self
        r = await _assign(c, hc, path, ["ghost@x.com", "c@x.com"], dry=True)
        assert [x["status"] for x in r["results"]] == ["unknown_user", "self"]
        # editor -> ok; dry run never notifies
        await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "editor"})
        await _assign(c, hc, path, ["g@x.com"], dry=True)
        assert p.store.inbox_list(_uid(app, "g@x.com")) == []
        r = await _assign(c, hc, path, ["G@x.com"])
        assert r["results"][0]["status"] == "ok"
        note = p.store.inbox_list(_uid(app, "g@x.com"))[0]
        assert note["kind"] == "assignment" and note["ref"]["path"] == path and note["ref"]["due"] == "2026-12-30"


async def test_manager_can_grant_on_assign_but_a_plain_editor_cannot(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        fid = await _create(c, app)
        await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "editor"})
        path = "Shared/Status Report/board.md"
        hg = _as_worker(app, "g@x.com", "tok-g")
        r = await _assign(c, hg, path, ["z@x.com"], grant=True)  # g is only an editor
        assert r["results"][0]["status"] == "no_access"
        hc = _as_worker(app, "c@x.com", "tok-c")
        r = await _assign(c, hc, path, ["z@x.com"], grant=True)
        assert r["results"][0]["status"] == "ok"
        zu = p.store.get_user(_uid(app, "z@x.com"))
        assert p.store.shared_role_for_user(p.store.get_shared_folder(fid), zu) == "editor"
        assert "grant_on_assign" in [a["action"] for a in p.store.list_shared_audit(fid)]


