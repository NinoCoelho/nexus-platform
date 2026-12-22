# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 read operations via /internal/m365/* (fake Graph, MockTransport)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

import httpx

from enterprise_fakes import GRAPH, client, make_user
from test_m365 import FakeM365Idp, _connect, _setup


class FakeGraph:
    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.throttle_once = False
        self.file_size = 20
        self.writes: list[tuple[str, str, bytes]] = []  # (method, path+query, body)
        self.existing_files = {"taken.md"}

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url)
        if not url.startswith(GRAPH):
            return None
        self.seen.append(request)
        assert request.headers["authorization"].startswith("Bearer access-")
        path = unquote(urlparse(url).path)
        if request.method != "GET" and not path.endswith("/search/query"):
            self.writes.append((request.method, unquote(url.removeprefix(GRAPH)), request.content))
            if path.endswith("/sendMail") or path.endswith("/reply") or path.endswith("/replyAll"):
                return httpx.Response(202)
            if request.method == "DELETE":
                return httpx.Response(204)
            if request.method == "PATCH":
                return httpx.Response(200, json={"id": "EV1"})
            if request.method == "PUT":
                name = path.split(":/")[1] if ":/" in path else ""
                if name in self.existing_files and "conflictBehavior=fail" in url:
                    return httpx.Response(409, json={"error": {"message": "SECRET-INTERNALS"}})
                return httpx.Response(201, json={"id": "NEW1", "webUrl": "https://sp/new"})
            if path.endswith("/me/messages"):
                return httpx.Response(201, json={"id": "DRAFT1", "webLink": "https://o/d"})
            return httpx.Response(201, json={"id": "EV9", "webLink": "https://o/e"})
        if self.throttle_once:
            self.throttle_once = False
            return httpx.Response(429, headers={"Retry-After": "0"}, json={})
        if path.endswith("/me/mailFolders/inbox/messages") or path.endswith("/me/messages"):
            return httpx.Response(200, json={"value": [{
                "id": "AAA=", "subject": "Hello", "from": {"emailAddress": {"name": "Bob", "address": "b@x.com"}},
                "receivedDateTime": "2026-01-01T00:00:00Z", "bodyPreview": "p" * 900, "isRead": False,
                "hasAttachments": True, "webLink": "https://o/1",
            }]})
        if path.endswith("/attachments"):
            return httpx.Response(200, json={"value": [{"id": "att1", "name": "a.pdf", "size": 10, "contentType": "application/pdf"}]})
        if path.startswith("/v1.0/me/messages/"):
            return httpx.Response(200, json={
                "id": "AAA=", "subject": "Hello", "from": {"emailAddress": {"name": "Bob", "address": "b@x.com"}},
                "toRecipients": [], "ccRecipients": [], "hasAttachments": True,
                "body": {"contentType": "text", "content": "x" * 30_000},
            })
        if path.endswith("/me/calendarView"):
            return httpx.Response(200, json={"value": [{
                "id": "EV1", "subject": "Sync", "start": {"dateTime": "2026-01-02T10:00:00", "timeZone": "UTC"},
                "end": {"dateTime": "2026-01-02T11:00:00", "timeZone": "UTC"}, "attendees": [],
            }]})
        if path.endswith("/search/query"):
            return httpx.Response(200, json={"value": [{"hitsContainers": [{"hits": [{
                "summary": "s", "resource": {"id": "I1", "name": "pol.txt", "webUrl": "https://sp/pol",
                                             "parentReference": {"driveId": "D1", "siteId": "S1"}},
            }]}]}]})
        if path.endswith("/content"):
            return httpx.Response(200, content=b"vacation policy: 30 days")
        if path.startswith("/v1.0/drives/D1/items/FOLDER"):
            return httpx.Response(200, json={"id": "FOLDER", "name": "dir", "folder": {}})
        if path.startswith("/v1.0/drives/D1/items/"):
            return httpx.Response(200, json={"id": "I1", "name": "pol.txt", "size": self.file_size, "webUrl": "https://sp/pol"})
        if path.endswith("/boom"):
            return httpx.Response(500, json={"error": {"message": "SECRET-INTERNALS"}})
        return httpx.Response(404, json={"error": {"message": "SECRET-INTERNALS"}})


ALL_SCOPES = ("offline_access https://graph.microsoft.com/Mail.ReadWrite Mail.Send "
              "Calendars.ReadWrite Files.ReadWrite.All Mail.Read")


async def _env(tmp_path: Path, *, allow_write: bool = False, grant: str | None = None):
    app, idp, master = await _setup(tmp_path)
    if allow_write:
        async with client(app, master) as m:
            await m.put("/admin/m365", json={"allow_write": True})
    idp.grant_scope = grant
    graph = FakeGraph()
    from enterprise_fakes import install_transport
    install_transport(app, graph.handle, idp.handle)
    user = await make_user(app, master, "ana@corp.com", "m365")
    await _connect(app, user)
    p = app.state.platform
    uid = p.enterprise.estore._all("SELECT user_id FROM m365_tokens")[0]["user_id"]
    p.supervisor._workers[uid] = SimpleNamespace(token="inst-ana", user_id=uid, proc=SimpleNamespace(poll=lambda: None))
    return app, graph, master, uid


def _w(token: str = "inst-ana") -> dict:
    return {"Authorization": f"Bearer {token}"}


async def test_mail_search_and_read_shapes(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path)
    async with client(app) as c:
        r = await c.post("/internal/m365/mail_search", headers=_w(), json={"query": 'inv"oice', "limit": 5})
        assert r.status_code == 200, r.text
        m = r.json()["messages"][0]
        assert m["from"]["email"] == "b@x.com" and len(m["preview"]) == 300 and m["unread"] is True
        req = graph.seen[-1]
        assert req.headers["consistencylevel"] == "eventual" and "$search" in str(req.url)
        assert 'inv"oice' not in str(req.url)
        r = await c.post("/internal/m365/mail_read", headers=_w(), json={"id": "AAA="})
        body = r.json()
        assert len(body["body"]) == 24_000 and body["truncated"] is True
        assert body["attachments"][0]["name"] == "a.pdf" and "note" not in body


async def test_ids_cannot_inject_path_or_query(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path)
    async with client(app) as c:
        r = await c.post("/internal/m365/mail_read", headers=_w(), json={"id": "x/../../me/drive?$x=1"})
        assert r.status_code in (200, 400)
        for req in graph.seen:
            assert req.url.path.count("/messages/") <= 1 and "?$x=1" not in str(req.url)
        r = await c.post("/internal/m365/mail_read", headers=_w(), json={"id": "bad\nid"})
        assert r.status_code == 400


async def test_calendar_and_sharepoint(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path)
    async with client(app) as c:
        assert (await c.post("/internal/m365/cal_list", headers=_w(), json={"start": "2026-01-02T00:00:00Z"})).status_code == 400
        r = await c.post("/internal/m365/cal_list", headers=_w(), json={"start": "2026-01-02T00:00:00Z", "end": "2026-01-03T00:00:00Z"})
        assert r.json()["events"][0]["subject"] == "Sync"
        r = await c.post("/internal/m365/sp_search", headers=_w(), json={"query": "policy"})
        hit = r.json()["results"][0]
        assert hit["drive_id"] == "D1" and hit["item_id"] == "I1"
        r = await c.post("/internal/m365/sp_read", headers=_w(), json={"drive_id": "D1", "item_id": "I1"})
        assert r.json()["content"].startswith("vacation policy")
        r = await c.post("/internal/m365/sp_read", headers=_w(), json={"drive_id": "D1", "item_id": "FOLDER"})
        assert r.status_code == 400 and "folder" in r.json()["error"]
        graph.file_size = 50 * 1_048_576
        r = await c.post("/internal/m365/sp_read", headers=_w(), json={"drive_id": "D1", "item_id": "I1"})
        assert r.status_code == 413


async def test_throttle_retry_and_error_bodies_not_forwarded(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path)
    async with client(app) as c:
        graph.throttle_once = True
        r = await c.post("/internal/m365/mail_search", headers=_w(), json={})
        assert r.status_code == 200  # one 429 retried
        r = await c.post("/internal/m365/cal_get", headers=_w(), json={"id": "nope"})
        assert r.status_code == 404 and "SECRET-INTERNALS" not in r.text


async def test_access_control(tmp_path: Path) -> None:
    app, graph, master, uid = await _env(tmp_path)
    async with client(app) as c:
        assert (await c.post("/internal/m365/mail_search", json={})).status_code == 401
        assert (await c.post("/internal/m365/mail_search", headers=_w("wrong"), json={})).status_code == 401
        for write_op in ("nope", "mail_forward_all"):
            assert (await c.post(f"/internal/m365/{write_op}", headers=_w(), json={})).status_code == 404
        # group loses the flag -> 403 on the very next call
        p = app.state.platform
        p.store.create_plan("none", "None", None, 25, 0, 20, "pool", "{}")
        p.store._conn.execute("UPDATE users SET plan_id='none' WHERE id=?", (uid,))
        p.store._conn.commit()
        r = await c.post("/internal/m365/mail_search", headers=_w(), json={})
        assert r.status_code == 403 and "can_m365" in r.json()["error"]
        p.store._conn.execute("UPDATE users SET plan_id='m365' WHERE id=?", (uid,))
        p.store._conn.commit()
        # disconnected user -> clear, structured error
        p.enterprise.m365.disconnect(uid)
        r = await c.post("/internal/m365/mail_search", headers=_w(), json={})
        assert r.status_code == 409 and r.json()["code"] == "not_connected"


def test_worker_env_exposes_m365_tools_only_to_allowed_groups(monkeypatch, tmp_path: Path) -> None:
    import json as _json

    from nexus_platform_server.spawn_env import build_worker_env

    plans = {"yes": {"flags_json": _json.dumps({"can_m365": True})}, "no": {"flags_json": "{}"}}

    class _Store:
        def get_plan(self, plan_id):
            return plans.get(plan_id)

        def get_user(self, user_id):
            return None

        def resolve_credentials_for_user(self, user):
            return []

        def disabled_skills(self, user_id):
            return []

    cfg = type("C", (), {"seed_skills": None, "bridge_tools": [], "data_dir": tmp_path,
                         "cache_dir": tmp_path / "cache", "gateway_base_url": "http://gw",
                         "ipc_dir": tmp_path / "ipc", "default_model": None})
    monkeypatch.setenv("NEXUS_PLATFORM_BRIDGE_TOOLS", "")
    monkeypatch.setenv("NEXUS_PLATFORM_M365", "1")  # stale inheritance must be cleared

    def env_for(plan_id: str, role: str = "user") -> dict[str, str]:
        return build_worker_env(
            cfg, _Store(), "u1",
            {"id": "u1", "status": "active", "role": role, "plan_id": plan_id, "home_path": str(tmp_path / "h")},
            uds_path="/tmp/u1.sock", token="t", satellite_status=None,
        )

    assert env_for("yes")["NEXUS_PLATFORM_M365"] == "1"
    assert "NEXUS_PLATFORM_M365" not in env_for("no")
    assert env_for("no", role="master")["NEXUS_PLATFORM_M365"] == "1"


async def test_writes_blocked_until_admin_enables_and_user_consents(tmp_path: Path) -> None:
    app, graph, master, uid = await _env(tmp_path)  # allow_write off
    async with client(app) as c:
        r = await c.post("/internal/m365/mail_send", headers=_w(), json={"to": ["a@x.com"]})
        assert r.status_code == 403 and r.json()["code"] == "write_disabled" and graph.writes == []
    async with client(app, master) as m:
        await m.put("/admin/m365", json={"allow_write": True})
    async with client(app) as c:  # user consented to read scopes only -> must reconnect
        r = await c.post("/internal/m365/mail_send", headers=_w(), json={"to": ["a@x.com"]})
        assert r.status_code == 403 and r.json()["code"] == "write_not_granted" and graph.writes == []


async def test_mail_writes(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=ALL_SCOPES)
    async with client(app) as c:
        r = await c.post("/internal/m365/mail_send", headers=_w(), json={
            "to": ["a@x.com"], "cc": "c@x.com", "bcc": ["boss@x.com"], "subject": "Oi", "body": "texto"})
        assert r.status_code == 200 and r.json()["sent"] is True
        method, path, body = graph.writes[-1]
        import json as _j
        sent = _j.loads(body)
        assert (method, path) == ("POST", "/me/sendMail") and sent["saveToSentItems"] is True
        assert sent["message"]["toRecipients"][0]["emailAddress"]["address"] == "a@x.com"
        assert sent["message"]["bccRecipients"][0]["emailAddress"]["address"] == "boss@x.com"
        assert sent["message"]["body"]["contentType"] == "Text"
        # validation: bad address, no recipient, too many
        for bad in ({"to": ["not-an-email"]}, {"to": ["a@x.com\nbcc: z@x.com"]}, {}, {"to": [f"u{i}@x.com" for i in range(51)]}):
            n = len(graph.writes)
            r = await c.post("/internal/m365/mail_send", headers=_w(), json=bad)
            assert r.status_code == 400 and len(graph.writes) == n
        r = await c.post("/internal/m365/mail_send", headers=_w(), json={"reply_to_id": "AAA=", "reply_all": True, "body": "ok"})
        assert r.status_code == 200 and graph.writes[-1][1] == "/me/messages/AAA=/replyAll"
        r = await c.post("/internal/m365/mail_draft", headers=_w(), json={"to": ["a@x.com"], "subject": "s", "body": "b"})
        assert r.json()["draft_id"] == "DRAFT1" and graph.writes[-1][1] == "/me/messages"


async def test_calendar_writes(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=ALL_SCOPES)
    async with client(app) as c:
        r = await c.post("/internal/m365/cal_create", headers=_w(), json={
            "subject": "Sync", "start": "2026-02-01T10:00:00", "end": "2026-02-01T11:00:00",
            "timezone": "America/Sao_Paulo", "attendees": ["p@x.com"], "location": "Sala 1"})
        assert r.json()["event_id"] == "EV9"
        ev = _j.loads(graph.writes[-1][2])
        assert ev["start"] == {"dateTime": "2026-02-01T10:00:00", "timeZone": "America/Sao_Paulo"}
        assert ev["attendees"][0]["emailAddress"]["address"] == "p@x.com"
        assert (await c.post("/internal/m365/cal_create", headers=_w(), json={"subject": "x"})).status_code == 400
        r = await c.post("/internal/m365/cal_update", headers=_w(), json={"id": "EV1", "location": "Sala 2"})
        assert r.json()["updated"] == ["location"] and graph.writes[-1][:2] == ("PATCH", "/me/events/EV1")
        assert (await c.post("/internal/m365/cal_update", headers=_w(), json={"id": "EV1"})).status_code == 400
        r = await c.post("/internal/m365/cal_delete", headers=_w(), json={"id": "EV1"})
        assert r.json()["deleted"] is True and graph.writes[-1][:2] == ("DELETE", "/me/events/EV1")


async def test_sharepoint_upload_never_overwrites_by_default(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=ALL_SCOPES)
    async with client(app) as c:
        ok = await c.post("/internal/m365/sp_upload", headers=_w(),
                          json={"drive_id": "D1", "name": "new.md", "content": "olá"})
        assert ok.status_code == 200 and ok.json()["item_id"] == "NEW1"
        method, path, body = graph.writes[-1]
        assert method == "PUT" and "conflictBehavior=fail" in path and body == "olá".encode()
        clash = await c.post("/internal/m365/sp_upload", headers=_w(),
                             json={"drive_id": "D1", "name": "taken.md", "content": "x"})
        assert clash.status_code == 409 and "SECRET-INTERNALS" not in clash.text
        over = await c.post("/internal/m365/sp_upload", headers=_w(),
                            json={"drive_id": "D1", "name": "taken.md", "content": "x", "overwrite": True})
        assert over.status_code == 200 and "conflictBehavior=replace" in graph.writes[-1][1]
        n = len(graph.writes)
        for bad in ("../x.md", "a/b.md", "", ".."):
            r = await c.post("/internal/m365/sp_upload", headers=_w(), json={"drive_id": "D1", "name": bad, "content": "x"})
            assert r.status_code == 400
        big = await c.post("/internal/m365/sp_upload", headers=_w(),
                           json={"drive_id": "D1", "name": "big.md", "content": "x" * (4 * 1_048_576 + 1)})
        assert big.status_code == 413 and len(graph.writes) == n
