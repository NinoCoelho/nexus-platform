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
        self.att_name, self.att_size = "contract.txt", 24
        self.chunks: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url)
        if url.startswith("https://upload.sp/"):  # pre-signed upload session: NO bearer token allowed
            assert "authorization" not in request.headers
            self.chunks.append(request.headers["content-range"])
            rng = request.headers["content-range"].split(" ")[1]
            end, total = rng.split("/")[0].split("-")[1], rng.split("/")[1]
            if int(end) + 1 == int(total):
                return httpx.Response(201, json={"id": "BIG1", "webUrl": "https://sp/big"})
            return httpx.Response(202, json={})
        if not url.startswith(GRAPH):
            return None
        self.seen.append(request)
        assert request.headers["authorization"].startswith("Bearer access-")
        path = unquote(urlparse(url).path)
        if request.method != "GET" and not path.endswith("/search/query"):
            self.writes.append((request.method, unquote(url.removeprefix(GRAPH)), request.content))
            if path.endswith("/createUploadSession"):
                if "taken.md" in path and "fail" in request.content.decode():
                    return httpx.Response(409, json={})
                return httpx.Response(200, json={"uploadUrl": "https://upload.sp/s1"})
            if path.endswith("/createLink"):
                j = __import__("json").loads(request.content)
                return httpx.Response(201, json={"link": {"webUrl": "https://sp/share", **j}})
            if path.endswith("/children") and __import__("json").loads(request.content).get("name") == "dup":
                return httpx.Response(409, json={"error": {"message": "SECRET-INTERNALS"}})
            if path.endswith(("/sendMail", "/reply", "/replyAll", "/forward")):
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
        if path == "/v1.0/drives/D1/items/I1/permissions":
            return httpx.Response(200, json={"value": [
                {"id": "p1", "roles": ["write"], "grantedToV2": {"user": {"displayName": "Bob"}}},
                {"id": "p2", "roles": ["read"], "link": {"scope": "anonymous", "type": "view"}}]})
        if path == "/v1.0/drives/D1/items/I1/versions":
            return httpx.Response(200, json={"value": [{"id": "2.0", "lastModifiedDateTime": "2026-01-01T00:00:00Z",
                                                        "size": 5, "lastModifiedBy": {"user": {"displayName": "Ana"}}}]})
        if path == "/v1.0/me/drive/items/ROOT1/children":
            return httpx.Response(200, json={"value": [{"id": "X1", "name": "mine.md", "size": 3, "webUrl": "https://od/x"}]})
        if path == "/v1.0/sites/S1/lists":
            return httpx.Response(200, json={"value": [
                {"id": "L1", "displayName": "Tarefas", "list": {"hidden": False}},
                {"id": "L2", "displayName": "Hidden", "list": {"hidden": True}}]})
        if path == "/v1.0/sites/S1/lists/L1/items":
            return httpx.Response(200, json={"value": [{"id": "7", "fields": {
                "Title": "A", "Status": "Open", "@odata.etag": "x", "_UIVersion": 1}}]})
        if path == "/v1.0/sites/S1/lists/L1/items/7":
            return httpx.Response(200, json={"id": "7", "fields": {"Title": "A", "Status": "Open"}})
        if path == "/v1.0/drives/D1/items/XL1/workbook/worksheets":
            return httpx.Response(200, json={"value": [{"name": "Plan1", "position": 0}]})
        if path == "/v1.0/drives/D1/items/XL1/workbook/worksheets/Plan1/range(address='A1:B2')":
            return httpx.Response(200, json={"address": "Plan1!A1:B2", "values": [["a", 1], ["b", 2]]})
        if path == "/v1.0/me/mailFolders":
            return httpx.Response(200, json={"value": [
                {"id": "F-INBOX", "displayName": "Inbox", "totalItemCount": 5, "unreadItemCount": 2, "childFolderCount": 1},
                {"id": "F-SENT", "displayName": "Sent Items", "totalItemCount": 9, "unreadItemCount": 0, "childFolderCount": 0}]})
        if path == "/v1.0/me/mailFolders/F-INBOX/childFolders":
            return httpx.Response(200, json={"value": [{"id": "F-KID", "displayName": "Clientes", "totalItemCount": 3}]})
        if path.endswith("/attachments/att1/$value"):
            return httpx.Response(200, content=b"contract text: 12 months")
        if path.endswith("/attachments/att1"):
            return httpx.Response(200, json={"@odata.type": "#microsoft.graph.fileAttachment", "id": "att1",
                                             "name": self.att_name, "size": self.att_size})
        if path.startswith("/v1.0/me/mailFolders/") and path.endswith("/messages") and "/inbox/" not in path:
            return httpx.Response(200, json={"value": [{
                "id": "AAA=", "subject": "Hello", "from": {"emailAddress": {"name": "Bob", "address": "b@x.com"}},
                "receivedDateTime": "2026-01-01T00:00:00Z", "bodyPreview": "p", "isRead": True,
                "hasAttachments": False, "webLink": "https://o/1"}]})
        if path == "/v1.0/me/chats":
            return httpx.Response(200, json={"value": [{
                "id": "C1", "topic": None, "chatType": "oneOnOne", "lastUpdatedDateTime": "2026-01-01T00:00:00Z",
                "members": [{"displayName": "Ana"}, {"displayName": "Bob"}]}]})
        if path == "/v1.0/me/chats/C1":
            return httpx.Response(200, json={"id": "C1", "chatType": "group", "topic": "Projeto",
                                             "members": [{"displayName": "Ana"}, {"email": "z@x.com"}]})
        if path.endswith("/messages") and ("/chats/" in path or "/channels/" in path):
            return httpx.Response(200, json={"value": [
                {"id": "m1", "messageType": "message", "createdDateTime": "2026-01-01T10:00:00Z",
                 "from": {"user": {"displayName": "Bob"}}, "webUrl": "https://t/m1",
                 "body": {"contentType": "html", "content": "<p>oi &amp; tchau<br>linha2</p>"}, "attachments": []},
                {"id": "m2", "messageType": "systemEventMessage", "body": {"contentType": "html", "content": "x"}},
                {"id": "m3", "messageType": "message", "deletedDateTime": "2026-01-01T11:00:00Z",
                 "body": {"contentType": "text", "content": "gone"}}]})
        if path == "/v1.0/me/joinedTeams":
            return httpx.Response(200, json={"value": [{"id": "T1", "displayName": "Vendas", "description": "d"}]})
        if path == "/v1.0/teams/T1/channels":
            return httpx.Response(200, json={"value": [{"id": "H1", "displayName": "Geral", "membershipType": "standard"}]})
        if path == "/v1.0/teams/T1":
            return httpx.Response(200, json={"id": "T1", "displayName": "Vendas"})
        if path == "/v1.0/teams/T1/channels/H1":
            return httpx.Response(200, json={"id": "H1", "displayName": "Geral"})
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


async def _env(tmp_path: Path, *, allow_write: bool = False, grant: str | None = None, packs: list[str] | None = None):
    app, idp, master = await _setup(tmp_path)
    if allow_write:
        async with client(app, master) as m:
            await m.put("/admin/m365", json={"allow_write": True})
    if packs:
        async with client(app, master) as m:
            await m.put("/admin/m365", json={"packs": packs})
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
        huge = await c.post("/internal/m365/sp_upload", headers=_w(),
                            json={"drive_id": "D1", "name": "huge.md", "content": "x" * (25 * 1_048_576 + 1)})
        assert huge.status_code == 413 and len(graph.writes) == n


TEAMS_GRANT = ALL_SCOPES + " Chat.Read ChatMessage.Send ChannelMessage.Send"


async def test_mail_folders_any_folder_attachment_and_forward(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=ALL_SCOPES)
    async with client(app) as c:
        r = await c.post("/internal/m365/mail_folders", headers=_w(), json={})
        folders = r.json()["folders"]
        assert [f["name"] for f in folders] == ["Inbox", "Sent Items", "Clientes"]
        assert folders[2]["parent"] == "Inbox" and folders[0]["unread"] == 2
        for folder, expect in (("trash", "/me/mailFolders/deleteditems/messages"),
                               ("Archive", "/me/mailFolders/archive/messages"),
                               ("F-KID", "/me/mailFolders/F-KID/messages"), ("", "/me/messages")):
            r = await c.post("/internal/m365/mail_search", headers=_w(), json={"folder": folder})
            assert r.status_code == 200 and unquote(urlparse(str(graph.seen[-1].url)).path) == "/v1.0" + expect
        r = await c.post("/internal/m365/mail_search", headers=_w(), json={"folder": "../../x?y"})
        assert r.status_code == 400  # a folder can never add path segments
        r = await c.post("/internal/m365/mail_attachment", headers=_w(), json={"id": "AAA=", "attachment_id": "att1"})
        assert r.json()["content"].startswith("contract text") and r.json()["name"] == "contract.txt"
        graph.att_size = 50 * 1_048_576
        r = await c.post("/internal/m365/mail_attachment", headers=_w(), json={"id": "AAA=", "attachment_id": "att1"})
        assert r.status_code == 413
        graph.att_size, graph.att_name = 24, "tool.exe"
        r = await c.post("/internal/m365/mail_attachment", headers=_w(), json={"id": "AAA=", "attachment_id": "att1"})
        assert r.status_code == 400 and "unsupported" in r.json()["error"]
        n = len(graph.writes)
        for bad in ({"id": "AAA="}, {"id": "AAA=", "to": ["nope"]}):
            assert (await c.post("/internal/m365/mail_forward", headers=_w(), json=bad)).status_code == 400
        assert len(graph.writes) == n
        r = await c.post("/internal/m365/mail_forward", headers=_w(), json={"id": "AAA=", "to": ["z@x.com"], "body": "fyi"})
        assert r.status_code == 200 and r.json()["forwarded_to"] == ["z@x.com"]
        method, path, body = graph.writes[-1]
        assert (method, path) == ("POST", "/me/messages/AAA=/forward")
        assert _j.loads(body) == {"toRecipients": [{"emailAddress": {"address": "z@x.com"}}], "comment": "fyi"}


async def test_teams_ops_blocked_until_admin_enables_the_pack(tmp_path: Path) -> None:
    app, graph, master, _ = await _env(tmp_path, allow_write=True, grant=TEAMS_GRANT)
    async with client(app) as c:
        for op, body in (("teams_chats", {}), ("teams_chat_send", {"chat_id": "C1", "body": "x"})):
            r = await c.post(f"/internal/m365/{op}", headers=_w(), json=body)
            assert r.status_code == 403 and r.json()["code"] == "pack_disabled"
        assert graph.writes == [] and not any("/chats" in str(q.url) for q in graph.seen)
    async with client(app, master) as m:
        view = (await m.put("/admin/m365", json={"packs": ["teams", "bogus"]})).json()
        assert view["packs"] == ["teams"] and "ChannelMessage.Read.All" in view["scopes"]
        assert "ChatMessage.Send" in view["scopes"] and "teams" in view["available_packs"]
        view = (await m.put("/admin/m365", json={"packs": []})).json()
        assert view["packs"] == [] and "Chat.Read" not in view["scopes"]


async def test_teams_reads(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path, grant=TEAMS_GRANT, packs=["teams"])
    async with client(app) as c:
        chats = (await c.post("/internal/m365/teams_chats", headers=_w(), json={})).json()["chats"]
        assert chats[0]["members"] == ["Ana", "Bob"] and chats[0]["type"] == "oneOnOne"
        chat = (await c.post("/internal/m365/teams_chat_get", headers=_w(), json={"chat_id": "C1"})).json()["chat"]
        assert chat["members"] == ["Ana", "z@x.com"] and chat["topic"] == "Projeto"
        msgs = (await c.post("/internal/m365/teams_chat_messages", headers=_w(), json={"chat_id": "C1"})).json()["messages"]
        assert [m["id"] for m in msgs] == ["m1"]  # system + deleted messages skipped
        assert msgs[0]["text"] == "oi & tchau\nlinha2" and msgs[0]["from"] == "Bob"
        assert (await c.post("/internal/m365/teams_list", headers=_w(), json={})).json()["teams"][0]["name"] == "Vendas"
        r = await c.post("/internal/m365/teams_channels", headers=_w(), json={"team_id": "T1"})
        assert r.json()["channels"][0]["channel_id"] == "H1"
        r = await c.post("/internal/m365/teams_channel_get", headers=_w(), json={"team_id": "T1", "channel_id": "H1"})
        assert r.json()["channel"] == {"team": "Vendas", "name": "Geral"}
        r = await c.post("/internal/m365/teams_channel_messages", headers=_w(), json={"team_id": "T1", "channel_id": "H1"})
        assert r.json()["messages"][0]["id"] == "m1"
        r = await c.post("/internal/m365/teams_chat_messages", headers=_w(), json={"chat_id": "C1/../../me"})
        assert r.status_code == 200  # quoted into ONE segment, never traverses
        assert not any("/me/chats/C1/../" in str(q.url) for q in graph.seen)
        assert (await c.post("/internal/m365/teams_chat_messages", headers=_w(), json={})).status_code == 400


async def test_teams_sends(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=TEAMS_GRANT, packs=["teams"])
    async with client(app) as c:
        r = await c.post("/internal/m365/teams_chat_send", headers=_w(), json={"chat_id": "C1", "body": " oi "})
        assert r.status_code == 200 and r.json()["sent"] is True
        method, path, body = graph.writes[-1]
        assert (method, path) == ("POST", "/chats/C1/messages")
        assert _j.loads(body) == {"body": {"contentType": "text", "content": "oi"}}  # always plain text
        r = await c.post("/internal/m365/teams_channel_send", headers=_w(),
                         json={"team_id": "T1", "channel_id": "H1", "body": "aviso"})
        assert r.status_code == 200 and graph.writes[-1][1] == "/teams/T1/channels/H1/messages"
        n = len(graph.writes)
        for op, bad in (("teams_chat_send", {"chat_id": "C1"}), ("teams_chat_send", {"chat_id": "C1", "body": "x" * 28_001}),
                        ("teams_chat_send", {"body": "x"}), ("teams_channel_send", {"team_id": "T1", "body": "x"})):
            assert (await c.post(f"/internal/m365/{op}", headers=_w(), json=bad)).status_code in (400, 413)
        assert len(graph.writes) == n


async def test_teams_write_needs_scope_and_allow_write(tmp_path: Path) -> None:
    app, graph, master, _ = await _env(tmp_path, grant=ALL_SCOPES, packs=["teams"])  # allow_write off
    async with client(app) as c:
        r = await c.post("/internal/m365/teams_chat_send", headers=_w(), json={"chat_id": "C1", "body": "x"})
        assert r.status_code == 403 and r.json()["code"] == "write_disabled"
    async with client(app, master) as m:
        await m.put("/admin/m365", json={"allow_write": True})
    async with client(app) as c:  # the user never consented to ChatMessage.Send -> reconnect
        r = await c.post("/internal/m365/teams_chat_send", headers=_w(), json={"chat_id": "C1", "body": "x"})
        assert r.status_code == 403 and r.json()["code"] == "write_not_granted" and graph.writes == []


def test_every_write_op_has_a_scope_and_the_gate_set_matches() -> None:
    """Keep in sync with worker/tests (APPROVAL_OPS): a write op nobody gated would be a hole."""
    from nexus_platform_server.m365_ops import OP_PACKS, READ_OPS, WRITE_OPS, WRITE_SCOPES

    assert set(WRITE_OPS) == set(WRITE_SCOPES) == {
        "mail_draft", "mail_send", "mail_forward", "cal_create", "cal_update", "cal_delete",
        "sp_upload", "teams_chat_send", "teams_channel_send",
        "sp_mkdir", "sp_rename", "sp_move", "sp_copy", "sp_delete", "sp_share_link",
        "list_item_create", "list_item_update", "xl_range_write", "xl_table_add"}
    assert not set(READ_OPS) & set(WRITE_OPS) and set(OP_PACKS) <= set(READ_OPS) | set(WRITE_OPS)


PH2_GRANT = ALL_SCOPES + " Sites.ReadWrite.All"


async def test_large_upload_uses_a_session_without_the_bearer_token(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=PH2_GRANT)
    size = 4 * 1_048_576 + 1
    async with client(app) as c:
        r = await c.post("/internal/m365/sp_upload", headers=_w(),
                         json={"drive_id": "D1", "name": "big.md", "content": "x" * size})
        assert r.status_code == 200 and r.json()["item_id"] == "BIG1" and r.json()["size"] == size
        assert len(graph.chunks) == 2 and graph.chunks[-1].endswith(f"/{size}")  # 3.2 MB chunks
        assert graph.writes[0][1].endswith("/root:/big.md:/createUploadSession")
        r = await c.post("/internal/m365/sp_upload", headers=_w(),
                         json={"drive_id": "D1", "name": "taken.md", "content": "x" * size})
        assert r.status_code == 409  # never overwrites by default, also on the session path


async def test_onedrive_personal_drive_and_item_info(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path, grant=PH2_GRANT)
    async with client(app) as c:
        r = await c.post("/internal/m365/sp_list", headers=_w(), json={"drive_id": "me", "item_id": "ROOT1"})
        assert r.json()["items"][0]["name"] == "mine.md"
        r = await c.post("/internal/m365/sp_item", headers=_w(), json={"drive_id": "D1", "item_id": "I1"})
        assert r.json()["item"]["name"] == "pol.txt"
        assert (await c.post("/internal/m365/sp_item", headers=_w(), json={"item_id": "I1"})).status_code == 400


async def test_permissions_and_versions(tmp_path: Path) -> None:
    app, _, _, _ = await _env(tmp_path)
    async with client(app) as c:
        perms = (await c.post("/internal/m365/sp_permissions", headers=_w(), json={"drive_id": "D1", "item_id": "I1"})).json()["permissions"]
        assert perms[0]["user"] == "Bob" and perms[1]["link_scope"] == "anonymous"
        v = (await c.post("/internal/m365/sp_versions", headers=_w(), json={"drive_id": "D1", "item_id": "I1"})).json()["versions"]
        assert v[0]["by"] == "Ana"


async def test_file_organisation_writes(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=PH2_GRANT)
    base = {"drive_id": "D1", "item_id": "I1"}
    async with client(app) as c:
        r = await c.post("/internal/m365/sp_mkdir", headers=_w(), json={"drive_id": "D1", "parent_id": "P1", "name": "Docs"})
        assert r.status_code == 200
        method, path, body = graph.writes[-1]
        assert (method, path) == ("POST", "/drives/D1/items/P1/children")
        assert _j.loads(body)["@microsoft.graph.conflictBehavior"] == "fail" and "folder" in _j.loads(body)
        r = await c.post("/internal/m365/sp_mkdir", headers=_w(), json={"drive_id": "D1", "name": "dup"})
        assert r.status_code == 409 and "SECRET-INTERNALS" not in r.text
        for bad in ("../x", "a/b", "", ".."):
            assert (await c.post("/internal/m365/sp_mkdir", headers=_w(), json={"drive_id": "D1", "name": bad})).status_code == 400
        r = await c.post("/internal/m365/sp_rename", headers=_w(), json={**base, "name": "new.md"})
        assert r.status_code == 200 and graph.writes[-1][:2] == ("PATCH", "/drives/D1/items/I1")
        await c.post("/internal/m365/sp_move", headers=_w(), json={**base, "parent_id": "P2"})
        assert _j.loads(graph.writes[-1][2])["parentReference"] == {"id": "P2"}
        assert (await c.post("/internal/m365/sp_move", headers=_w(), json=base)).status_code == 400  # needs a destination
        r = await c.post("/internal/m365/sp_copy", headers=_w(), json={**base, "parent_id": "P2"})
        assert r.json()["accepted"] is True and "conflictBehavior=fail" in graph.writes[-1][1]
        r = await c.post("/internal/m365/sp_delete", headers=_w(), json=base)
        assert r.json()["deleted"] is True and graph.writes[-1][:2] == ("DELETE", "/drives/D1/items/I1")
        r = await c.post("/internal/m365/sp_share_link", headers=_w(), json=base)
        assert _j.loads(graph.writes[-1][2]) == {"type": "view", "scope": "organization"}  # internal by default
        assert r.json()["link"] == "https://sp/share"
        r = await c.post("/internal/m365/sp_share_link", headers=_w(), json={**base, "type": "edit", "scope": "anonymous"})
        assert r.json()["scope"] == "anonymous"
        assert (await c.post("/internal/m365/sp_share_link", headers=_w(), json={**base, "scope": "users"})).status_code == 400
        r = await c.post("/internal/m365/sp_delete", headers=_w(), json={"drive_id": "D1", "item_id": "../x"})
        assert "/items/..%2Fx" in str(graph.seen[-1].url)  # quoted into ONE path segment


async def test_lists_pack_gate_and_ops(tmp_path: Path) -> None:
    import json as _j

    app, graph, master, _ = await _env(tmp_path, allow_write=True, grant=PH2_GRANT)
    args = {"site_id": "S1", "list_id": "L1"}
    async with client(app) as c:
        r = await c.post("/internal/m365/lists_list", headers=_w(), json={"site_id": "S1"})
        assert r.status_code == 403 and r.json()["code"] == "pack_disabled"
        r = await c.post("/internal/m365/list_item_create", headers=_w(), json={**args, "fields": {"Title": "x"}})
        assert r.status_code == 403 and r.json()["code"] == "pack_disabled" and graph.writes == []
    async with client(app, master) as m:
        v = (await m.put("/admin/m365", json={"packs": ["lists"]})).json()
        assert "Sites.ReadWrite.All" in v["scopes"]
    async with client(app) as c:
        r = await c.post("/internal/m365/lists_list", headers=_w(), json={"site_id": "S1"})
        assert [x["name"] for x in r.json()["lists"]] == ["Tarefas"]  # hidden lists are not shown
        r = await c.post("/internal/m365/list_items", headers=_w(), json={**args, "filter": "fields/Status eq 'Open'"})
        assert r.json()["items"] == [{"item_id": "7", "fields": {"Title": "A", "Status": "Open"}, "modified": None, "link": None}]
        assert graph.seen[-1].headers["prefer"].startswith("HonorNonIndexed")
        r = await c.post("/internal/m365/list_item_get", headers=_w(), json={**args, "item_id": "7"})
        assert r.json()["item"]["fields"]["Status"] == "Open"
        r = await c.post("/internal/m365/list_item_create", headers=_w(), json={**args, "fields": {"Title": "novo", "N": 3}})
        assert r.status_code == 200 and graph.writes[-1][:2] == ("POST", "/sites/S1/lists/L1/items")
        assert _j.loads(graph.writes[-1][2]) == {"fields": {"Title": "novo", "N": 3}}
        r = await c.post("/internal/m365/list_item_update", headers=_w(), json={**args, "item_id": "7", "fields": {"Status": "Done"}})
        assert r.json()["updated"] == ["Status"] and graph.writes[-1][:2] == ("PATCH", "/sites/S1/lists/L1/items/7/fields")
        n = len(graph.writes)
        for bad in ({}, {"fields": {}}, {"fields": {"a/b": 1}}, {"fields": {"A": {"x": 1}}}, {"fields": {f"c{i}": 1 for i in range(51)}}):
            assert (await c.post("/internal/m365/list_item_create", headers=_w(), json={**args, **bad})).status_code == 400
        assert len(graph.writes) == n


async def test_excel_ops(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=PH2_GRANT)
    b = {"drive_id": "D1", "item_id": "XL1"}
    async with client(app) as c:
        assert (await c.post("/internal/m365/xl_sheets", headers=_w(), json=b)).json()["sheets"][0]["name"] == "Plan1"
        r = await c.post("/internal/m365/xl_range_read", headers=_w(), json={**b, "sheet": "Plan1", "range": "A1:B2"})
        assert r.json()["values"] == [["a", 1], ["b", 2]]
        r = await c.post("/internal/m365/xl_range_write", headers=_w(), json={**b, "sheet": "Plan1", "range": "$A$1:B2", "values": [["x", 1], ["y", 2]]})
        assert r.json()["written"] == 4
        method, path, body = graph.writes[-1]
        assert (method, path) == ("PATCH", "/drives/D1/items/XL1/workbook/worksheets/Plan1/range(address='A1:B2')")
        assert _j.loads(body) == {"values": [["x", 1], ["y", 2]]}
        r = await c.post("/internal/m365/xl_table_add", headers=_w(), json={**b, "table": "Vendas", "values": [["a", 1]]})
        assert r.json()["rows_added"] == 1 and graph.writes[-1][1].endswith("/tables/Vendas/rows/add")
        n = len(graph.writes)
        for op, bad in (("xl_range_write", {"range": "A1'); drop", "values": [[1]]}),
                        ("xl_range_write", {"range": "A1", "values": [['=HYPERLINK("http://evil")']]}),
                        ("xl_range_write", {"range": "A1", "values": [[{"a": 1}]]}),
                        ("xl_range_write", {"range": "A1:Z999", "values": [[1] * 2001]}),
                        ("xl_range_write", {"range": "A1", "values": []}),
                        ("xl_table_add", {"table": "../x", "values": [[1]]})):
            r = await c.post(f"/internal/m365/{op}", headers=_w(), json={**b, "sheet": "Plan1", **bad})
            assert r.status_code == 400, (op, bad)
        assert len(graph.writes) == n
