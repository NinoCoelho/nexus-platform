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


async def test_manager_group_members_are_notified_and_can_decide(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        fid = await _create(c, app)  # owner c@x.com (ctrl)
        await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                    json={"subject_type": "group", "subject_id": "ops", "role": "manager"})
        # z@x.com is in group ops; the requester is a plain user of another group
        p.auth.create_user("r@x.com", "pw123456", role="user", plan_id="ctrl")
        await _req(c, app, "r@x.com")
        for who in ("c@x.com", "g@x.com", "z@x.com"):
            kinds = [i["kind"] for i in p.store.inbox_list(_uid(app, who))]
            assert "shared_access_request" in kinds, who
        rid = (await c.get("/api/shared-access-requests", headers=_h(app, "z@x.com"))).json()[0]["id"]
        ok = await c.post(f"/api/shared-access-requests/{rid}/decide", headers=_h(app, "z@x.com"),
                          json={"approve": True, "role": "editor"})
        assert ok.status_code == 200 and ok.json()["role"] == "editor"


async def test_decision_clears_the_notice_for_every_manager(app) -> None:
    async with _client(app) as c:
        fid = await _create(c, app)
        heads = {e: _h(app, e) for e in ("c@x.com", "z@x.com")}  # login is rate limited
        await c.put(f"/api/shared-folders/{fid}/grants", headers=heads["c@x.com"],
                    json={"subject_type": "user", "subject_id": _uid(app, "z@x.com"), "role": "manager"})
        await _req(c, app, "g@x.com")
        for email in ("c@x.com", "z@x.com"):
            assert len((await c.get("/api/inbox?unread=true&kind=shared_access_request", headers=heads[email])).json()["items"]) == 1
        rid = (await c.get("/api/shared-access-requests", headers=heads["c@x.com"])).json()[0]["id"]
        await c.post(f"/api/shared-access-requests/{rid}/decide", headers=heads["c@x.com"], json={"approve": False})
        for email in ("c@x.com", "z@x.com"):
            assert len((await c.get("/api/inbox?unread=true&kind=shared_access_request", headers=heads[email])).json()["items"]) == 0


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


async def test_inbox_pages_filters_searches_and_marks_unread(app) -> None:
    store = app.state.platform.store
    me, actor = _uid(app, "g@x.com"), _uid(app, "c@x.com")
    ids = [store.inbox_add(me, "assignment" if n % 2 else "completion", f"item {n} 100%", actor_id=actor)
           for n in range(5)]
    async with _client(app) as c:
        h = _h(app, "g@x.com")

        async def got(qs: str) -> list[int]:
            return [i["id"] for i in (await c.get(f"/api/inbox?{qs}", headers=h)).json()["items"]]

        assert await got("limit=2") == ids[:-3:-1]
        assert await got(f"limit=2&before_id={ids[3]}") == [ids[2], ids[1]]
        assert await got("kind=assignment") == [ids[3], ids[1]]
        assert await got("q=item%202") == [ids[2]]
        assert await got("q=100%25") == ids[::-1]
        assert await got("q=_tem") == []  # LIKE wildcards are literal
        first = (await c.get("/api/inbox?limit=1", headers=h)).json()["items"][0]
        assert first["actor_email"] == "c@x.com"
        await c.post("/api/inbox/read", headers=h, json={"ids": [ids[0]]})
        assert (await c.post("/api/inbox/unread", headers=h, json={"ids": [ids[0]]})).json()["marked"] == 1
        other = _h(app, "z@x.com")
        assert (await c.post("/api/inbox/unread", headers=other, json={"ids": [ids[0]]})).json()["marked"] == 0


async def test_audit_is_readable_and_manager_only(app) -> None:
    async with _client(app) as c:
        fid = await _create(c, app)
        h = _h(app, "c@x.com")
        await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                    json={"subject_type": "group", "subject_id": "ops", "role": "reader"})
        await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "editor"})
        rows = (await c.get(f"/api/shared-folders/{fid}/audit", headers=h)).json()
        assert [(r["action"], r["subject_type"], r["role"]) for r in rows[:2]] == [
            ("grant", "user", "editor"), ("grant", "group", "reader")]
        assert rows[0]["actor"] == "c@x.com" and rows[0]["subject"] == "g@x.com"
        assert rows[1]["subject"] != "ops" or app.state.platform.store.list_plans()
        denied = await c.get(f"/api/shared-folders/{fid}/audit", headers=_h(app, "g@x.com"))
        assert denied.status_code in (403, 404)


async def test_access_changes_notify_only_who_was_affected(app) -> None:
    store = app.state.platform.store
    async with _client(app) as c:
        fid = await _create(c, app)
        h = _h(app, "c@x.com")
        g = _uid(app, "g@x.com")

        def notes(uid: str) -> list[str]:
            return [i["ref"]["change"] for i in store.inbox_list(uid, kinds=["shared_access_change"])][::-1]

        async def put(subject_type: str, sid: str, role: str) -> None:
            await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                        json={"subject_type": subject_type, "subject_id": sid, "role": role})

        await put("user", g, "reader")
        await put("user", g, "reader")  # nothing changed, no second notice
        await put("user", g, "editor")
        await c.delete(f"/api/shared-folders/{fid}/grants/user/{g}", headers=h)
        assert notes(g) == ["granted", "changed", "removed"]
        await put("group", "ops", "reader")
        assert notes(_uid(app, "z@x.com")) == ["granted"]
        assert notes(_uid(app, "c@x.com")) == []  # the actor
        await put("*", "", "reader")
        assert notes(_uid(app, "z@x.com")) == ["granted"]  # "Everyone" never notifies


async def test_comment_notifies_only_people_who_can_read_the_folder(app) -> None:
    store = app.state.platform.store
    async with _client(app) as c:
        fid = await _create(c, app)
        g = _uid(app, "g@x.com")
        store.put_shared_grant(fid, "user", g, "reader", _uid(app, "c@x.com"))
        hw = _as_worker(app, "c@x.com", "tok-comment")

        async def comment(path: str) -> list[str]:
            r = await c.post("/internal/shared/assign", headers=hw, json={
                "kind": "kanban_card", "path": path, "item_id": "k1", "title": "T", "event": "comment",
                "body": "hi", "author": "c@x.com", "dry_run": False,
                "assignees": ["c@x.com", "g@x.com", "z@x.com", "ghost@x.com"]})
            return [x["email"] for x in r.json()["results"]]

        assert await comment("Shared/Status Report/board.md") == ["g@x.com"]
        assert await comment("private/board.md") == []
        note = store.inbox_list(g, kinds=["comment"])[0]
        assert note["body"] == "hi" and note["ref"]["item_id"] == "k1"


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
        assert p.store.inbox_list(_uid(app, "g@x.com"), kinds=["assignment"]) == []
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
        assert p.store.inbox_list(_uid(app, "g@x.com"), kinds=["assignment"]) == []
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


async def _assignable(c, app, email, path, q=""):
    r = await c.get("/api/shared-assignable", headers=_h(app, email), params={"path": path, "q": q})
    assert r.status_code == 200
    return r.json()


async def test_assignable_lists_only_editors_of_the_folder(app) -> None:
    async with _client(app) as c:
        fid = await _create(c, app)
        path = "Shared/Status Report/board.md"
        await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "editor"})
        r = await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                        json={"subject_type": "user", "subject_id": _uid(app, "z@x.com"), "role": "reader"})
        assert r.status_code == 200  # z really is a member, just not an editor
        got = await _assignable(c, app, "c@x.com", path)
        assert got["shared"] is True
        assert sorted(u["email"] for u in got["users"]) == ["c@x.com", "g@x.com"]  # reader z excluded
        only_g = await _assignable(c, app, "c@x.com", path, q="G@")
        assert [u["email"] for u in only_g["users"]] == ["g@x.com"]


async def test_assignable_private_file_or_non_member_only_offers_self(app) -> None:
    async with _client(app) as c:
        await _create(c, app)
        priv = await _assignable(c, app, "c@x.com", "notes/b.md")
        assert [u["email"] for u in priv["users"]] == ["c@x.com"] and priv["shared"] is False
        # z is not a member: no list of members leaks, same shape as a private file
        out = await _assignable(c, app, "z@x.com", "Shared/Status Report/board.md")
        assert [u["email"] for u in out["users"]] == ["z@x.com"] and out["shared"] is False


async def test_assignable_agrees_with_assign_validation(app) -> None:
    """Everything the picker offers must also pass the write-time check."""
    async with _client(app) as c:
        fid = await _create(c, app)
        path = "Shared/Status Report/board.md"
        await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "editor"})
        hc = _as_worker(app, "c@x.com", "tok-c")
        offered = [u["email"] for u in (await _assignable(c, app, "c@x.com", path))["users"]]
        r = await _assign(c, hc, path, offered, dry=True)
        assert all(x["status"] in ("ok", "self") for x in r["results"])


# --- phase 4: skills shared at the source --------------------------------------


def _make_skill(app, email: str, name: str, extra: str = "") -> Path:
    from nexus_platform_server import shared_skills as SS

    user = app.state.platform.store.get_user(_uid(app, email))
    d = SS.skill_dir(str(user["home_path"]), name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Daily status. Use for status.\n{extra}---\nAsk questions.\n",
        encoding="utf-8")
    return d


async def test_share_skill_overlay_points_at_the_source_and_follows_grants(app) -> None:
    from nexus_platform_server import shared_skills as SS

    p = app.state.platform
    src = _make_skill(app, "c@x.com", "status-diario")
    async with _client(app) as c:
        h = _h(app, "c@x.com")
        assert (await c.post("/api/shared-skills", json={"name": "nope"}, headers=h)).status_code == 422
        r = await c.post("/api/shared-skills", json={"name": "status-diario"}, headers=h)
        sid = r.json()["id"]
        assert (await c.post("/api/shared-skills", json={"name": "status-diario"}, headers=h)).status_code == 409
        g = p.store.get_user(_uid(app, "g@x.com"))
        assert SS.source_overlay(p.store, g) == {}
        r = await c.put(f"/api/shared-skills/{sid}/grants", headers=h,
                        json={"subject_type": "group", "subject_id": "ops"})
        assert r.status_code == 200 and r.json()["folder_access"] == []
        ov = SS.source_overlay(p.store, g)
        assert ov == {"status-diario": {"path": str(src), "owner": "c@x.com", "v": ov["status-diario"]["v"]}}
        assert ov["status-diario"]["v"]  # content stamp: owner edits must change the fingerprint
        # the owner never gets their own skill back as a reference
        assert SS.source_overlay(p.store, p.store.get_user(_uid(app, "c@x.com"))) == {}
        other = (await c.get("/api/shared-skills", headers=_h(app, "g@x.com"))).json()
        assert other["shared_with_me"] == [{"name": "status-diario", "owner": "c@x.com"}] and other["mine"] == []
        # revoke and unshare
        assert (await c.delete(f"/api/shared-skills/{sid}/grants/group/ops", headers=h)).status_code == 200
        assert SS.source_overlay(p.store, g) == {}


async def test_only_the_owner_manages_a_shared_skill(app) -> None:
    _make_skill(app, "c@x.com", "status-diario")
    async with _client(app) as c:
        sid = (await c.post("/api/shared-skills", json={"name": "status-diario"},
                            headers=_h(app, "c@x.com"))).json()["id"]
        for call in (c.put(f"/api/shared-skills/{sid}/grants", headers=_h(app, "g@x.com"),
                           json={"subject_type": "*", "subject_id": "*"}),
                     c.delete(f"/api/shared-skills/{sid}", headers=_h(app, "g@x.com"))):
            assert (await call).status_code == 404


async def test_builtin_and_org_skills_cannot_be_shared(app) -> None:
    d = _make_skill(app, "c@x.com", "builtin-one")
    (d / ".meta.json").write_text('{"trust": "builtin"}', encoding="utf-8")
    d2 = _make_skill(app, "c@x.com", "org-one")
    (d2 / ".org-managed").write_text("", encoding="utf-8")
    async with _client(app) as c:
        for n in ("builtin-one", "org-one"):
            r = await c.post("/api/shared-skills", json={"name": n}, headers=_h(app, "c@x.com"))
            assert r.status_code == 422


async def test_sharing_reports_and_fixes_folder_access_the_skill_needs(app) -> None:
    p = app.state.platform
    _make_skill(app, "c@x.com", "status-diario", extra="shared_folders:\n  - Status Report\n  - Ghost\n")
    async with _client(app) as c:
        h = _h(app, "c@x.com")
        fid = await _create(c, app)  # c owns "Status Report"
        sid = (await c.post("/api/shared-skills", json={"name": "status-diario"}, headers=h)).json()["id"]
        body = {"subject_type": "group", "subject_id": "ops"}
        rep = (await c.put(f"/api/shared-skills/{sid}/grants", headers=h, json=body)).json()["folder_access"]
        by = {x["folder"]: x for x in rep}
        assert by["Status Report"]["status"] == "needs_grant" and by["Status Report"]["users"]
        assert by["Ghost"]["status"] == "missing_folder"
        g = p.store.get_user(_uid(app, "g@x.com"))
        assert p.store.shared_role_for_user(p.store.get_shared_folder(fid), g) is None
        rep = (await c.put(f"/api/shared-skills/{sid}/grants", headers=h,
                           json={**body, "grant_folders": True})).json()["folder_access"]
        assert {x["folder"]: x["status"] for x in rep}["Status Report"] == "granted"
        assert p.store.shared_role_for_user(p.store.get_shared_folder(fid), g) == "editor"
        # a skill owner who does not manage the folder cannot hand out its access
        _make_skill(app, "g@x.com", "other", extra="shared_folders:\n  - Status Report\n")
        sid2 = (await c.post("/api/shared-skills", json={"name": "other"}, headers=_h(app, "g@x.com"))).json()["id"]
        rep = (await c.put(f"/api/shared-skills/{sid2}/grants", headers=_h(app, "g@x.com"),
                           json={"subject_type": "user", "subject_id": _uid(app, "m@x.com"),
                                 "grant_folders": True})).json()["folder_access"]
        assert [x["status"] for x in rep] == ["needs_manager"] and rep[0]["users"] == ["m@x.com"]
        mu = p.store.get_user(_uid(app, "m@x.com"))
        assert p.store.shared_role_for_user(p.store.get_shared_folder(fid), mu) is None


async def test_inactive_owner_stops_sharing(app) -> None:
    from nexus_platform_server import shared_skills as SS

    p = app.state.platform
    _make_skill(app, "c@x.com", "status-diario")
    async with _client(app) as c:
        h = _h(app, "c@x.com")
        sid = (await c.post("/api/shared-skills", json={"name": "status-diario"}, headers=h)).json()["id"]
        await c.put(f"/api/shared-skills/{sid}/grants", headers=h, json={"subject_type": "*", "subject_id": "*"})
    g = p.store.get_user(_uid(app, "g@x.com"))
    assert "status-diario" in SS.source_overlay(p.store, g)
    p.store._conn.execute("UPDATE users SET status='disabled' WHERE id=?", (_uid(app, "c@x.com"),))
    p.store._conn.commit()
    assert SS.source_overlay(p.store, g) == {}


async def test_grants_come_with_human_labels(app) -> None:
    async with _client(app) as c:
        fid = await _create(c, app)
        h = _h(app, "c@x.com")
        await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "reader"})
        await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                    json={"subject_type": "group", "subject_id": "ops", "role": "editor"})
        await c.put(f"/api/shared-folders/{fid}/grants", headers=h,
                    json={"subject_type": "*", "subject_id": "*", "role": "reader"})
        got = (await c.get(f"/api/shared-folders/{fid}", headers=h)).json()
        labels = {(g["subject_type"], g["label"]) for g in got["grants"]}
        assert labels == {("user", "g@x.com"), ("group", "Ops"), ("*", "")}
        assert got["owner_email"] == "c@x.com"
        assert (await c.get("/api/shared-folders", headers=h)).json()[0]["owner_email"] == "c@x.com"


async def test_completion_notifies_co_assignees_without_granting_or_blocking(app) -> None:
    p = app.state.platform
    async with _client(app) as c:
        fid = await _create(c, app)
        await c.put(f"/api/shared-folders/{fid}/grants", headers=_h(app, "c@x.com"),
                    json={"subject_type": "user", "subject_id": _uid(app, "g@x.com"), "role": "editor"})
        path = "Shared/Status Report/board.md"
        hg = _as_worker(app, "g@x.com", "tok-g")
        body = {"kind": "kanban_card", "path": path, "item_id": "k1", "title": "Close books",
                "dry_run": False, "event": "completed"}
        # g completes; co-assignees: c (owner) and z (no access, must be skipped silently)
        r = (await c.post("/internal/shared/assign", headers=hg,
                          json={**body, "assignees": ["c@x.com", "z@x.com", "g@x.com"]})).json()
        assert r["ok"] is True
        got = p.store.inbox_list(_uid(app, "c@x.com"))
        assert [n["kind"] for n in got] == ["completion"]
        assert got[0]["ref"]["path"] == path and "g@x.com completed a card" in got[0]["title"]
        assert p.store.inbox_list(_uid(app, "z@x.com")) == []
        assert p.store.inbox_list(_uid(app, "g@x.com"), kinds=["completion"]) == []  # the completer is never told
        # an unknown event is rejected
        bad = await c.post("/internal/shared/assign", headers=hg,
                           json={**body, "assignees": ["c@x.com"], "event": "nope"})
        assert bad.status_code == 422
