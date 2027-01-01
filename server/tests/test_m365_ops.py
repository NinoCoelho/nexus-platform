# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 read operations via /internal/m365/* (fake Graph, MockTransport)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote, urlparse

import httpx
import pytest

from enterprise_fakes import GRAPH, client, make_user
from test_m365 import FakeM365Idp, _connect, _setup


BOX = "operacao@corp.com"


class FakeGraph:
    def __init__(self) -> None:
        self.urls: list[str] = []
        self.seen: list[httpx.Request] = []
        self.throttle_once = False
        self.file_size = 20
        self.writes: list[tuple[str, str, bytes]] = []  # (method, path+query, body)
        self.existing_files = {"taken.md"}
        self.att_name, self.att_size = "contract.txt", 24
        self.chunks: list[str] = []
        self.batched: list[tuple[str, str, Any]] = []
        self.chat_status = 201
        self.users_status: int | None = None  # forces this status on /users/ (shared mailbox) calls

    def _batch(self, request: httpx.Request) -> httpx.Response:
        import json as _j

        out = []
        for r in _j.loads(request.content)["requests"]:
            self.batched.append((r["method"], r["url"], r.get("body")))
            missing = "MISSING" in r["url"]
            if r["method"] == "GET":
                mid = unquote(r["url"].split("/me/messages/")[1].split("?")[0])
                body = {} if missing else {"id": mid, "subject": f"Assunto {mid}",
                                           "from": {"emailAddress": {"name": "S", "address": "s@x.com"}}}
            else:
                body = {}
            out.append({"id": r["id"], "status": 404 if missing else 200, "body": body})
        return httpx.Response(200, json={"responses": out})

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = unquote(str(request.url))
        if url.startswith(GRAPH):
            self.urls.append(url.removeprefix(GRAPH))
            if f"/users/{BOX}/" in url:  # a shared mailbox answers like the user's own
                if self.users_status:
                    return httpx.Response(self.users_status, json={"error": {"message": "SECRET-INTERNALS"}})
                request = httpx.Request(request.method, url.replace(f"/users/{BOX}/", "/me/"),
                                        headers=request.headers, content=request.content)
        return self._handle(request)

    def _handle(self, request: httpx.Request) -> httpx.Response | None:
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
        if path == "/v1.0/$batch":
            return self._batch(request)
        if request.method != "GET" and not path.endswith("/search/query"):
            self.writes.append((request.method, unquote(url.removeprefix(GRAPH)), request.content))
            if path.endswith("/createUploadSession"):
                if "taken.md" in path and "fail" in request.content.decode():
                    return httpx.Response(409, json={})
                return httpx.Response(200, json={"uploadUrl": "https://upload.sp/s1"})
            if path == "/v1.0/chats":
                body = {"id": "19:a_b@unq.gbl.spaces"} if self.chat_status == 201 else {"error": {"message": "SECRET-INTERNALS"}}
                return httpx.Response(self.chat_status, json=body)
            if path.endswith("/createLink"):
                j = __import__("json").loads(request.content)
                return httpx.Response(201, json={"link": {"webUrl": "https://sp/share", **j}})
            if path.endswith("/children") and __import__("json").loads(request.content).get("name") == "dup":
                return httpx.Response(409, json={"error": {"message": "SECRET-INTERNALS"}})
            if path.endswith("/findMeetingTimes"):
                return httpx.Response(200, json={"meetingTimeSuggestions": [{
                    "confidence": 100, "meetingTimeSlot": {"start": {"dateTime": "2026-01-05T10:00:00"},
                                                           "end": {"dateTime": "2026-01-05T10:30:00"}},
                    "attendeeAvailability": [{"attendee": {"emailAddress": {"address": "b@x.com"}}, "availability": "free"}]}]})
            if path.endswith("/getSchedule"):
                return httpx.Response(200, json={"value": [{
                    "scheduleId": "b@x.com", "availabilityView": "0022",
                    "scheduleItems": [{"status": "busy", "subject": "SECRET-TITLE",
                                       "start": {"dateTime": "2026-01-05T11:00:00"}, "end": {"dateTime": "2026-01-05T12:00:00"}}]}]})
            if path.endswith(("/accept", "/decline", "/tentativelyAccept")):
                return httpx.Response(202)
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
            if path.endswith(("/createReply", "/createReplyAll", "/createForward")):
                return httpx.Response(201, json={"id": "DRAFT2", "body": {
                    "contentType": "html", "content": "<html><body lang=pt><hr>quoted</body></html>"}})
            if path.endswith("/send"):
                return httpx.Response(202)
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
        if path == "/v1.0/me/mailboxSettings/automaticRepliesSetting":
            return httpx.Response(200, json={"status": "scheduled", "externalAudience": "none",
                                             "internalReplyMessage": "<b>Fora</b>",
                                             "scheduledStartDateTime": {"dateTime": "2026-01-02T08:00:00"}})
        if path == "/v1.0/me/people":
            return httpx.Response(200, json={"value": [{"displayName": "Ana Souza",
                                                        "scoredEmailAddresses": [{"address": "Ana@x.com"}]}]})
        if path == "/v1.0/users":
            return httpx.Response(200, json={"value": [
                {"displayName": "Ana Souza", "mail": "ana@x.com", "jobTitle": "CFO"},
                {"displayName": "Ana Lima", "mail": "alima@x.com", "department": "RH"}]})
        if path == "/v1.0/me/todo/lists":
            return httpx.Response(200, json={"value": [{"id": "TL1", "displayName": "Tarefas"}]})
        if path == "/v1.0/me/todo/lists/TL1/tasks":
            return httpx.Response(200, json={"value": [{"id": "T1", "title": "Pagar", "status": "notStarted",
                                                        "dueDateTime": {"dateTime": "2026-02-01T00:00:00"}}]})
        if path == "/v1.0/me/todo/lists/TL1/tasks/T1":
            return httpx.Response(200, json={"id": "T1", "title": "Pagar", "status": "notStarted"})
        if path == "/v1.0/me/planner/plans":
            return httpx.Response(200, json={"value": [{"id": "PL1", "title": "Projeto"}]})
        if path in ("/v1.0/me/planner/tasks", "/v1.0/planner/plans/PL1/tasks"):
            return httpx.Response(200, json={"value": [
                {"id": "PT1", "title": "Aberta", "percentComplete": 0, "planId": "PL1"},
                {"id": "PT2", "title": "Feita", "percentComplete": 100, "planId": "PL1"}]})
        if path == "/v1.0/planner/tasks/PT1":
            return httpx.Response(200, json={"@odata.etag": 'W/"etag1"', "id": "PT1", "title": "Aberta", "percentComplete": 0})
        if path == "/v1.0/planner/plans/PL1/buckets":
            return httpx.Response(200, json={"value": [{"id": "B1", "name": "Em andamento"}]})
        if path == "/v1.0/planner/tasks/PT1/details":
            return httpx.Response(200, json={"@odata.etag": 'W/"det1"', "description": "antes",
                                             "checklist": {"C1": {"title": "um", "isChecked": False},
                                                           "C2": {"title": "dois", "isChecked": True}}})
        if path.lower() == "/v1.0/users/bob@x.com":
            return httpx.Response(200, json={"id": "U-BOB"})
        if path.startswith("/v1.0/users/") and path.endswith("@x.com"):
            return httpx.Response(404, json={})
        if path == "/v1.0/me/events/EVT-ON":
            return httpx.Response(200, json={"subject": "Reunião", "isOnlineMeeting": True,
                                             "onlineMeeting": {"joinUrl": "https://teams/join/abc"}})
        if path == "/v1.0/me/events/EVT-OFF":
            return httpx.Response(200, json={"subject": "Almoço", "isOnlineMeeting": False})
        if path == "/v1.0/me/onlineMeetings":
            return httpx.Response(200, json={"value": [{"id": "OM1"}]})
        if path == "/v1.0/me/onlineMeetings/OM1/transcripts":
            return httpx.Response(200, json={"value": [
                {"id": "TR0", "createdDateTime": "2026-01-01T00:00:00Z"},
                {"id": "TR1", "createdDateTime": "2026-01-02T00:00:00Z"}]})
        if path == "/v1.0/me/onlineMeetings/OM1/transcripts/TR1/content":
            vtt = ("WEBVTT\n\n1\n00:00:00.000 --> 00:00:03.000\n<v Ana>Bom dia a todos</v>\n\n"
                   "2\n00:00:03.000 --> 00:00:05.000\n<v Bob>Vamos começar</v>\n" + "x\n" * 13000)
            return httpx.Response(200, content=vtt.encode())
        if path == "/v1.0/me/calendarView" and ("%24top=100" in url or "$top=100" in url):
            return httpx.Response(200, json={"value": [
                {"id": "EVT-ON", "subject": "Reunião", "isOnlineMeeting": True,
                 "start": {"dateTime": "2026-01-02T10:00:00"}, "end": {"dateTime": "2026-01-02T11:00:00"}},
                {"id": "EVT-OFF", "subject": "Almoço", "isOnlineMeeting": False}]})
        if path == "/v1.0/me/mailFolders/inbox/messageRules":
            return httpx.Response(200, json={"value": [{"id": "R1", "displayName": "Old", "sequence": 3, "isEnabled": True,
                                                        "actions": {"markAsRead": True}}]})
        folders = {"deleteditems": ("F-TRASH", "ROOT"), "junkemail": ("F-JUNK", "ROOT"), "archive": ("F-ARCH", "ROOT"),
                   "F-ARCH": ("F-ARCH", "ROOT"), "F-TRASH": ("F-TRASH", "ROOT"), "F-BINNED": ("F-BINNED", "F-TRASH")}
        ref = path.removeprefix("/v1.0/me/mailFolders/")
        if ref in folders:
            return httpx.Response(200, json={"id": folders[ref][0], "parentFolderId": folders[ref][1]})
        if ref in ("ROOT", "recoverableitemsdeletions"):
            return httpx.Response(404, json={})
        if path == "/v1.0/me/mailFolders":
            return httpx.Response(200, json={"value": [
                {"id": "F-INBOX", "displayName": "Inbox", "totalItemCount": 5, "unreadItemCount": 2, "childFolderCount": 1},
                {"id": "F-SENT", "displayName": "Sent Items", "totalItemCount": 9, "unreadItemCount": 0, "childFolderCount": 0}]})
        if path == "/v1.0/me/mailFolders/F-INBOX/childFolders":
            return httpx.Response(200, json={"value": [{"id": "F-KID", "displayName": "Clientes", "totalItemCount": 3}]})
        if path == "/v1.0/me/mailFolders/archive/childFolders":
            return httpx.Response(200, json={"value": []})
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
        if path == "/v1.0/me":
            return httpx.Response(200, json={"id": "ME-ID", "userPrincipalName": "me@x.com", "mail": "Me.Alias@x.com"})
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
            reqs = __import__("json").loads(request.content)["requests"] if request.content else []
            vals = []
            for r in reqs or [{"entityTypes": ["driveItem"]}]:
                if r["entityTypes"] == ["message"]:
                    res = {"id": "MSG1", "subject": "Fatura", "from": {"emailAddress": {"address": "f@x.com"}},
                           "webLink": "https://o/m"}
                else:
                    res = {"id": "I1", "name": "pol.txt", "webUrl": "https://sp/pol",
                           "parentReference": {"driveId": "D1", "siteId": "S1"}}
                vals.append({"hitsContainers": [{"hits": [{"summary": "s", "resource": res}]}]})
            return httpx.Response(200, json={"value": vals})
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


TEAMS_GRANT = ALL_SCOPES + " Chat.Read ChatMessage.Send ChannelMessage.Send Chat.Create"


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


async def test_teams_direct_opens_the_chat_and_sends(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=TEAMS_GRANT, packs=["teams"])
    url = "/internal/m365/teams_direct_send"
    async with client(app) as c:
        r = await c.post(url, headers=_w(), json={"to": "bob#1@x.com", "body": " oi "})
        assert r.status_code == 200 and r.json()["sent"] is True
        assert r.json()["chat_id"] == "19:a_b@unq.gbl.spaces"
        (m1, p1, b1), (m2, p2, b2) = graph.writes
        assert (m1, p1, m2, p2) == ("POST", "/chats", "POST", "/chats/19:a_b@unq.gbl.spaces/messages")
        chat = _j.loads(b1)
        assert chat["chatType"] == "oneOnOne" and [m["roles"] for m in chat["members"]] == [["owner"]] * 2
        assert [m["user@odata.bind"] for m in chat["members"]] == [
            f"{GRAPH}/users('ME-ID')", f"{GRAPH}/users('bob%231@x.com')"]
        assert _j.loads(b2) == {"body": {"contentType": "text", "content": "oi"}}
        graph.writes.clear()
        for bad in ({"body": "x"}, {"to": "nope", "body": "x"}, {"to": "a'b@x.com", "body": "x"},
                    {"to": ["a@x.com", "b@x.com"], "body": "x"}, {"to": "bob@x.com"},
                    {"to": "bob@x.com", "body": "x" * 28_001},
                    {"to": "ME@x.com", "body": "x"}, {"to": "me.alias@x.com", "body": "x"}):
            assert (await c.post(url, headers=_w(), json=bad)).status_code in (400, 413)
        assert graph.writes == []  # nothing is created for an invalid request
        for status in (400, 403, 404):
            graph.writes.clear()
            graph.chat_status = status
            r = await c.post(url, headers=_w(), json={"to": "ghost@x.com", "body": "x"})
            assert r.status_code == status and "SECRET" not in r.text
            assert ("recipient not found" in r.json()["error"]) is (status != 403)
            assert [w[1] for w in graph.writes] == ["/chats"]  # no chat -> no message


async def test_teams_direct_gates(tmp_path: Path) -> None:
    old_grant = TEAMS_GRANT.replace(" Chat.Create", "")  # connected before Chat.Create existed
    app, graph, master, _ = await _env(tmp_path, grant=old_grant)
    body = {"to": "bob@x.com", "body": "x"}
    for change, code in (({}, "pack_disabled"), ({"packs": ["teams"]}, "write_disabled"),
                         ({"allow_write": True}, "write_not_granted")):
        if change:
            async with client(app, master) as m:
                await m.put("/admin/m365", json=change)
        async with client(app) as c:
            r = await c.post("/internal/m365/teams_direct_send", headers=_w(), json=body)
            assert r.status_code == 403 and r.json()["code"] == code
    async with client(app) as c:  # the older sends keep working without reconnecting
        r = await c.post("/internal/m365/teams_chat_send", headers=_w(), json={"chat_id": "C1", "body": "x"})
        assert r.status_code == 200
    assert [w[1] for w in graph.writes] == ["/chats/C1/messages"]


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
        "sp_upload", "teams_chat_send", "teams_channel_send", "teams_direct_send",
        "sp_mkdir", "sp_rename", "sp_move", "sp_copy", "sp_delete", "sp_share_link",
        "list_item_create", "list_item_update", "xl_range_write", "xl_table_add",
        "mail_mark_read", "mail_flag", "mail_categorize", "mail_move", "mail_delete", "mailbox_auto_reply_set",
        "mail_importance", "mail_folder_create", "mail_rule_create", "mail_rule_delete",
        "cal_respond", "todo_create", "todo_update", "planner_create", "planner_complete",
        "planner_update", "planner_details_update"}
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


PH3_GRANT = ALL_SCOPES + " Tasks.ReadWrite MailboxSettings.ReadWrite"


async def test_mail_batch_ops(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=PH3_GRANT)
    async with client(app) as c:
        r = await c.post("/internal/m365/mail_brief", headers=_w(), json={"ids": ["A=", "MISSING1"]})
        m = r.json()["messages"]
        assert m[0]["subject"] == "Assunto A=" and m[0]["found"] and m[1]["found"] is False
        assert (await c.post("/internal/m365/mail_brief", headers=_w(), json={"ids": ["MISSING1"]})).status_code == 404
        graph.batched.clear()
        r = await c.post("/internal/m365/mail_mark_read", headers=_w(), json={"ids": ["A=", "B=", "MISSING1"]})
        assert (r.json()["done"], r.json()["failed"]) == (2, 1)
        assert graph.batched[0] == ("PATCH", "/me/messages/A%3D", {"isRead": True})
        await c.post("/internal/m365/mail_mark_read", headers=_w(), json={"id": "A=", "read": False})
        assert graph.batched[-1][2] == {"isRead": False}
        await c.post("/internal/m365/mail_flag", headers=_w(), json={"ids": ["A="], "flag": "complete"})
        assert graph.batched[-1][2] == {"flag": {"flagStatus": "complete"}}
        await c.post("/internal/m365/mail_categorize", headers=_w(), json={"ids": ["A="], "categories": ["Azul", "Cliente"]})
        assert graph.batched[-1][2] == {"categories": ["Azul", "Cliente"]}
        await c.post("/internal/m365/mail_move", headers=_w(), json={"ids": ["A="], "folder": "archive"})
        assert graph.batched[-1] == ("POST", "/me/messages/A%3D/move", {"destinationId": "archive"})
        await c.post("/internal/m365/mail_move", headers=_w(), json={"ids": ["A="], "folder": "F-KID"})
        assert graph.batched[-1][2] == {"destinationId": "F-KID"}
        r = await c.post("/internal/m365/mail_delete", headers=_w(), json={"ids": ["A="]})
        assert graph.batched[-1][2] == {"destinationId": "deleteditems"} and "Deleted Items" in r.json()["note"]
        n = len(graph.batched)
        for op, bad in (("mail_mark_read", {}), ("mail_mark_read", {"ids": []}), ("mail_mark_read", {"ids": [f"m{i}" for i in range(51)]}),
                        ("mail_flag", {"ids": ["A="], "flag": "urgent"}), ("mail_categorize", {"ids": ["A="], "categories": "x"}),
                        ("mail_categorize", {"ids": ["A="], "categories": ["x"] * 11}), ("mail_move", {"ids": ["A="]}),
                        ("mail_move", {"ids": ["A="], "folder": "bad\nfolder"})):
            assert (await c.post(f"/internal/m365/{op}", headers=_w(), json=bad)).status_code == 400, (op, bad)
        assert len(graph.batched) == n
        big = {"ids": [f"m{i}" for i in range(45)]}
        graph.batched.clear()
        assert (await c.post("/internal/m365/mail_mark_read", headers=_w(), json=big)).json()["done"] == 45
        assert len([b for b in graph.seen if str(b.url).endswith("/$batch")]) >= 3  # chunks of 20


async def test_mailbox_pack_and_auto_reply(tmp_path: Path) -> None:
    import json as _j

    app, graph, master, _ = await _env(tmp_path, allow_write=True, grant=PH3_GRANT)
    async with client(app) as c:
        r = await c.post("/internal/m365/mailbox_auto_reply_get", headers=_w(), json={})
        assert r.status_code == 403 and r.json()["code"] == "pack_disabled"
    async with client(app, master) as m:
        v = (await m.put("/admin/m365", json={"packs": ["mailbox"]})).json()
        assert "MailboxSettings.ReadWrite" in v["scopes"]
    async with client(app) as c:
        r = await c.post("/internal/m365/mailbox_auto_reply_get", headers=_w(), json={})
        assert r.json()["auto_reply"]["status"] == "scheduled"
        r = await c.post("/internal/m365/mailbox_auto_reply_set", headers=_w(), json={
            "status": "scheduled", "message": "Férias <script>x</script>\nvolto dia 10", "audience": "contactsOnly",
            "start": "2026-01-02T08:00:00", "end": "2026-01-10T08:00:00", "timezone": "E. South America Standard Time"})
        assert r.status_code == 200
        method, path, body = graph.writes[-1]
        s = _j.loads(body)["automaticRepliesSetting"]
        assert (method, path) == ("PATCH", "/me/mailboxSettings") and s["externalAudience"] == "contactsOnly"
        assert "<script>" not in s["internalReplyMessage"] and "&lt;script&gt;" in s["internalReplyMessage"] and "<br>" in s["internalReplyMessage"]
        assert s["scheduledStartDateTime"]["timeZone"] == "E. South America Standard Time"
        await c.post("/internal/m365/mailbox_auto_reply_set", headers=_w(), json={"status": "disabled"})
        assert _j.loads(graph.writes[-1][2]) == {"automaticRepliesSetting": {"status": "disabled"}}
        n = len(graph.writes)
        for bad in ({"status": "on"}, {"status": "alwaysEnabled"}, {"status": "alwaysEnabled", "message": "x", "audience": "everyone"},
                    {"status": "scheduled", "message": "x"}):
            assert (await c.post("/internal/m365/mailbox_auto_reply_set", headers=_w(), json=bad)).status_code == 400
        assert len(graph.writes) == n


async def test_scheduling_and_respond(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=PH3_GRANT, packs=["people"])
    win = {"start": "2026-01-05T09:00:00", "end": "2026-01-05T18:00:00", "timezone": "UTC"}
    async with client(app) as c:
        r = await c.post("/internal/m365/cal_find_times", headers=_w(), json={**win, "attendees": ["b@x.com"], "duration_minutes": 45})
        sug = r.json()["suggestions"][0]
        assert sug["start"] == "2026-01-05T10:00:00" and sug["attendees"][0]["availability"] == "free"
        sent = _j.loads(graph.writes[-1][2]) if graph.writes else None
        req = next(q for q in reversed(graph.seen) if str(q.url).endswith("/findMeetingTimes"))
        body = _j.loads(req.content)
        assert body["meetingDuration"] == "PT45M" and body["attendees"][0]["emailAddress"]["address"] == "b@x.com"
        r = await c.post("/internal/m365/cal_free_busy", headers=_w(), json={**win, "people": ["b@x.com"]})
        sch = r.json()["schedules"][0]
        assert sch["view_30min"] == "0022" and sch["busy"][0]["status"] == "busy" and "SECRET-TITLE" not in r.text
        assert (await c.post("/internal/m365/cal_find_times", headers=_w(), json=win)).status_code == 400
        assert (await c.post("/internal/m365/cal_find_times", headers=_w(), json={**win, "attendees": ["nope"]})).status_code == 400
        r = await c.post("/internal/m365/cal_respond", headers=_w(), json={"id": "EV1", "response": "decline", "comment": "conflito"})
        assert r.status_code == 200 and graph.writes[-1][1] == "/me/events/EV1/decline"
        assert _j.loads(graph.writes[-1][2]) == {"comment": "conflito", "sendResponse": True}
        await c.post("/internal/m365/cal_respond", headers=_w(), json={"id": "EV1", "response": "tentative"})
        assert graph.writes[-1][1] == "/me/events/EV1/tentativelyAccept"
        assert (await c.post("/internal/m365/cal_respond", headers=_w(), json={"id": "EV1", "response": "maybe"})).status_code == 400
        r = await c.post("/internal/m365/cal_create", headers=_w(), json={
            "subject": "Sync", "start": "2026-01-05T10:00:00", "end": "2026-01-05T10:30:00", "online_meeting": True})
        assert r.status_code == 200
        ev = _j.loads(graph.writes[-1][2])
        assert ev["isOnlineMeeting"] is True and ev["onlineMeetingProvider"] == "teamsForBusiness"


async def test_people_and_unified_search(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path, grant=PH3_GRANT, packs=["people"])
    async with client(app) as c:
        r = await c.post("/internal/m365/people_find", headers=_w(), json={"query": "ana"})
        people = r.json()["people"]
        assert [p["email"] for p in people] == ["ana@x.com", "alima@x.com"]  # deduped, lower-cased
        assert people[0]["title"] == "CFO" or people[0]["name"] == "Ana Souza"
        assert (await c.post("/internal/m365/people_find", headers=_w(), json={"query": "a"})).status_code == 400
        r = await c.post("/internal/m365/search_all", headers=_w(), json={"query": "fatura"})
        out = r.json()
        assert out["mail"][0]["subject"] == "Fatura" and out["files"][0]["name"] == "pol.txt"
        r = await c.post("/internal/m365/search_all", headers=_w(), json={"query": "x", "kinds": ["files"]})
        assert r.json()["mail"] == [] and len(r.json()["files"]) == 1
        for bad in ({}, {"query": "x", "kinds": ["chats"]}, {"query": "x", "kinds": []}):
            assert (await c.post("/internal/m365/search_all", headers=_w(), json=bad)).status_code == 400


async def test_tasks_todo_and_planner(tmp_path: Path) -> None:
    import json as _j

    app, graph, master, _ = await _env(tmp_path, allow_write=True, grant=PH3_GRANT)
    async with client(app) as c:
        assert (await c.post("/internal/m365/todo_lists", headers=_w(), json={})).json()["code"] == "pack_disabled"
    async with client(app, master) as m:
        await m.put("/admin/m365", json={"packs": ["tasks"]})
    async with client(app) as c:
        assert (await c.post("/internal/m365/todo_lists", headers=_w(), json={})).json()["lists"][0]["list_id"] == "TL1"
        r = await c.post("/internal/m365/todo_tasks", headers=_w(), json={"list_id": "TL1"})
        assert r.json()["tasks"][0]["title"] == "Pagar" and "%24filter" in str(graph.seen[-1].url) or "$filter" in str(graph.seen[-1].url)
        r = await c.post("/internal/m365/todo_create", headers=_w(), json={"list_id": "TL1", "title": "Nova", "due": "2026-02-01", "importance": "high"})
        assert r.status_code == 200 and graph.writes[-1][:2] == ("POST", "/me/todo/lists/TL1/tasks")
        assert _j.loads(graph.writes[-1][2])["dueDateTime"] == {"dateTime": "2026-02-01", "timeZone": "UTC"}
        r = await c.post("/internal/m365/todo_update", headers=_w(), json={"list_id": "TL1", "task_id": "T1", "status": "completed"})
        assert r.json()["updated"] == ["status"] and graph.writes[-1][:2] == ("PATCH", "/me/todo/lists/TL1/tasks/T1")
        r = await c.post("/internal/m365/todo_task_get", headers=_w(), json={"list_id": "TL1", "task_id": "T1"})
        assert r.json()["task"]["title"] == "Pagar"
        n = len(graph.writes)
        for op, bad in (("todo_create", {"list_id": "TL1"}), ("todo_create", {"list_id": "TL1", "title": "  "}),
                        ("todo_update", {"list_id": "TL1", "task_id": "T1"}),
                        ("todo_update", {"list_id": "TL1", "task_id": "T1", "status": "done"}),
                        ("planner_create", {"title": "x"}), ("planner_create", {"plan_id": "PL1"})):
            assert (await c.post(f"/internal/m365/{op}", headers=_w(), json=bad)).status_code == 400, (op, bad)
        assert len(graph.writes) == n
        assert (await c.post("/internal/m365/planner_plans", headers=_w(), json={})).json()["plans"][0]["plan_id"] == "PL1"
        assert [t["id"] for t in (await c.post("/internal/m365/planner_tasks", headers=_w(), json={})).json()["tasks"]] == ["PT1"]
        r = await c.post("/internal/m365/planner_tasks", headers=_w(), json={"plan_id": "PL1", "include_completed": True})
        assert len(r.json()["tasks"]) == 2
        r = await c.post("/internal/m365/planner_create", headers=_w(), json={"plan_id": "PL1", "title": "Revisar", "bucket_id": "B1"})
        assert _j.loads(graph.writes[-1][2]) == {"planId": "PL1", "title": "Revisar", "bucketId": "B1"}
        r = await c.post("/internal/m365/planner_complete", headers=_w(), json={"task_id": "PT1"})
        assert r.json()["completed"] is True and graph.writes[-1][:2] == ("PATCH", "/planner/tasks/PT1")
        assert _j.loads(graph.writes[-1][2]) == {"percentComplete": 100}
        assert graph.seen[-1].headers["if-match"] == 'W/"etag1"'  # optimistic concurrency


async def test_meetings_transcripts(tmp_path: Path) -> None:
    app, graph, master, _ = await _env(tmp_path, grant=PH3_GRANT, packs=["meetings"])
    async with client(app) as c:
        ms = (await c.post("/internal/m365/meetings_list", headers=_w(), json={})).json()["meetings"]
        assert [m["event_id"] for m in ms] == ["EVT-ON"]  # only online meetings
        r = await c.post("/internal/m365/meetings_transcript", headers=_w(), json={"event_id": "EVT-ON"})
        out = r.json()
        assert out["text"].startswith("Ana: Bom dia a todos\nBob: Vamos começar") and "-->" not in out["text"]
        assert out["subject"] == "Reunião" and out["next_offset"] == 24_000 and out["total_chars"] > 24_000
        r = await c.post("/internal/m365/meetings_transcript", headers=_w(), json={"event_id": "EVT-ON", "offset": 24_000})
        assert r.json()["text"].startswith("x") and r.json()["next_offset"] is None
        assert any("TR1" in str(q.url) for q in graph.seen) and not any("TR0" in str(q.url) for q in graph.seen)  # newest
        r = await c.post("/internal/m365/meetings_transcript", headers=_w(), json={"event_id": "EVT-OFF"})
        assert r.status_code == 400 and "not an online meeting" in r.json()["error"]


async def test_follow_up_importance_and_folders(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=PH3_GRANT)
    async with client(app) as c:
        async def call(op: str, body: dict):
            return await c.post(f"/internal/m365/{op}", headers=_w(), json=body)

        await call("mail_flag", {"ids": ["A="], "start": "2026-03-01", "due": "2026-03-05", "timezone": "UTC"})
        assert graph.batched[-1][2] == {"flag": {
            "flagStatus": "flagged",
            "startDateTime": {"dateTime": "2026-03-01T00:00:00", "timeZone": "UTC"},
            "dueDateTime": {"dateTime": "2026-03-05T00:00:00", "timeZone": "UTC"}}}
        await call("mail_flag", {"ids": ["A="], "due": "2020-01-01"})  # past due: start = due
        assert graph.batched[-1][2]["flag"]["startDateTime"]["dateTime"] == "2020-01-01T00:00:00"
        await call("mail_importance", {"ids": ["A="], "importance": "high"})
        assert graph.batched[-1] == ("PATCH", "/me/messages/A%3D", {"importance": "high"})
        await call("mail_draft", {"to": ["b@x.com"], "subject": "s", "body": "b", "importance": "low"})
        assert _j.loads(graph.writes[-1][2])["importance"] == "low"
        await call("mail_folder_create", {"name": "Clientes", "parent": "archive"})
        method, path, body = graph.writes[-1]
        assert (method, path, _j.loads(body)) == ("POST", "/me/mailFolders/archive/childFolders", {"displayName": "Clientes"})
        n, b = len(graph.writes), len(graph.batched)
        for op, bad in (("mail_flag", {"ids": ["A="], "due": "tomorrow"}),
                        ("mail_flag", {"ids": ["A="], "due": "2026-03-05T10:00:00Z"}),
                        ("mail_flag", {"ids": ["A="], "start": "2026-03-05", "due": "2026-03-01"}),
                        ("mail_flag", {"ids": ["A="], "flag": "complete", "due": "2026-03-05"}),
                        ("mail_importance", {"ids": ["A="], "importance": "urgent"}),
                        ("mail_send", {"reply_to_id": "M1", "body": "x", "importance": "high"}),
                        ("mail_forward", {"id": "M1", "to": ["b@x.com"], "importance": "high"}),
                        ("mail_folder_create", {"name": " "})):
            assert (await call(op, bad)).status_code == 400, (op, bad)
        assert (len(graph.writes), len(graph.batched)) == (n, b)


def _deep_mailbox(graph: "FakeGraph") -> None:
    """Clientes (paged root listing) / CD-Horizon / OI1148, with a message in the last one."""
    tree = {"R": ("Top of Information Store", ""), "F-CLI": ("Clientes", "R"), "F-HOR": ("CD-Horizon", "F-CLI"),
            "F-OI": ("OI1148", "F-HOR"), "F-OLD": ("Antigos", "R")}
    usual = graph._handle

    def folder(fid: str) -> dict:
        name, parent = tree[fid]
        kids = sum(1 for _, up in tree.values() if up == fid)
        return {"id": fid, "displayName": name, "parentFolderId": parent, "totalItemCount": 1,
                "childFolderCount": kids}

    def handle(request: httpx.Request) -> httpx.Response | None:
        path = unquote(urlparse(str(request.url)).path)
        if path == "/v1.0/me/mailFolders":
            if "skip=1" in str(request.url):
                return httpx.Response(200, json={"value": [folder("F-OLD")]})
            return httpx.Response(200, json={"value": [folder("F-CLI")],
                                             "@odata.nextLink": f"{GRAPH}/me/mailFolders?skip=1"})
        if path == "/v1.0/me/messages":
            msg = {"id": "M1", "subject": "Pedido", "parentFolderId": "F-OI"}
            return httpx.Response(200, json={"value": [msg, {**msg, "id": "M2"},
                                                       {**msg, "id": "M3", "parentFolderId": "F-GONE"}]})
        if path.startswith("/v1.0/me/mailFolders/"):
            ref, _, rest = path.removeprefix("/v1.0/me/mailFolders/").partition("/")
            ref = "R" if ref == "msgfolderroot" else ref
            if ref not in tree:
                return httpx.Response(404, json={})
            if rest == "childFolders":
                return httpx.Response(200, json={"value": [folder(k) for k, v in tree.items() if v[1] == ref]})
            return httpx.Response(200, json=folder(ref))
        return usual(request)

    graph._handle = handle  # type: ignore[method-assign]


async def test_mail_folders_at_any_depth_with_paths(tmp_path: Path) -> None:
    from nexus_platform_server import m365_ops

    app, graph, _, _ = await _env(tmp_path)
    _deep_mailbox(graph)
    async with client(app) as c:
        async def call(op: str, body: dict):
            r = await c.post(f"/internal/m365/{op}", headers=_w(), json=body)
            assert r.status_code == 200, r.text
            return r.json()

        top = await call("mail_folders", {})
        assert [f["path"] for f in top["folders"]] == ["Clientes", "Antigos", "Clientes/CD-Horizon"]
        assert top["truncated"] is False and top["folders"][2]["has_children"] is True
        deep = await call("mail_folders", {"parent": "F-HOR"})
        assert deep["folder"]["path"] == "Clientes/CD-Horizon"
        assert [(f["id"], f["path"], f["parent_id"]) for f in deep["folders"]] == [
            ("F-OI", "Clientes/CD-Horizon/OI1148", "F-HOR")]

        graph.urls.clear()
        found = (await call("mail_search", {}))["messages"]
        assert [m["folder"]["path"] for m in found] == ["Clientes/CD-Horizon/OI1148"] * 2 + [None]
        assert sum("/mailFolders/F-OI?" in u for u in graph.urls) == 1  # cached within the call
        r = await c.post("/internal/m365/mail_folders", headers=_w(), json={"parent": "../x?y"})
        assert r.status_code == 400

        depth, m365_ops._FOLDER_DEPTH = m365_ops._FOLDER_DEPTH, 3  # exactly as deep as the tree
        try:
            assert (await call("mail_search", {}))["messages"][0]["folder"]["path"] == "Clientes/CD-Horizon/OI1148"
        finally:
            m365_ops._FOLDER_DEPTH = depth
        seconds, m365_ops._FOLDER_SECONDS = m365_ops._FOLDER_SECONDS, 0.0  # out of time: messages, no paths
        try:
            assert [m["folder"]["path"] for m in (await call("mail_search", {}))["messages"]] == [None] * 3
        finally:
            m365_ops._FOLDER_SECONDS = seconds

        limit, m365_ops._MAX_FOLDERS = m365_ops._MAX_FOLDERS, 2
        try:
            cut = await call("mail_folders", {})
        finally:
            m365_ops._MAX_FOLDERS = limit
        assert len(cut["folders"]) == 2 and cut["truncated"] is True


async def test_inbox_rules_are_gated_and_cannot_leak_or_destroy_mail(tmp_path: Path) -> None:
    import json as _j

    app, graph, master, _ = await _env(tmp_path, allow_write=True, grant=PH3_GRANT)
    rule = {"name": "News", "conditions": {"from": ["n@x.com"], "subject_contains": "digest"},
            "actions": {"move_to": "archive", "mark_read": True, "importance": "low"}}
    async with client(app) as c:
        r = await c.post("/internal/m365/mail_rule_create", headers=_w(), json=rule)
        assert r.status_code == 403 and r.json()["code"] == "pack_disabled"
    async with client(app, master) as m:
        await m.put("/admin/m365", json={"packs": ["mailbox"]})
    async with client(app) as c:
        async def call(op: str, body: dict):
            return await c.post(f"/internal/m365/{op}", headers=_w(), json=body)

        assert (await call("mail_rules", {})).json()["rules"][0]["rule_id"] == "R1"
        assert (await call("mail_rule_create", rule)).status_code == 200
        method, path, body = graph.writes[-1]
        assert (method, path) == ("POST", "/me/mailFolders/inbox/messageRules")
        assert _j.loads(body) == {
            "displayName": "News", "sequence": 4, "isEnabled": True,
            "conditions": {"fromAddresses": [{"emailAddress": {"address": "n@x.com"}}], "subjectContains": ["digest"]},
            "actions": {"moveToFolder": "F-ARCH", "markAsRead": True, "markImportance": "low"}}
        n = len(graph.writes)
        for actions in ({"forward_to": ["e@evil.com"]}, {"redirect_to": ["e@evil.com"]}, {"delete": True},
                        {"mark_read": True, "permanentDelete": True}, {"move_to": "trash"}, {"move_to": "junk"},
                        {"move_to": "F-TRASH"}, {"move_to": "F-BINNED"}, {"move_to": "recoverableitemsdeletions"},
                        {"stop": True}, {}):
            assert (await call("mail_rule_create", {**rule, "actions": actions})).status_code >= 400, actions
        for conditions in ({}, {"header": "x"}, {"from": "not-an-address"}):
            assert (await call("mail_rule_create", {**rule, "conditions": conditions})).status_code == 400, conditions
        assert len(graph.writes) == n
        assert (await call("mail_rule_delete", {"rule_id": "R1"})).json()["deleted"] is True
        assert graph.writes[-1][:2] == ("DELETE", "/me/mailFolders/inbox/messageRules/R1")


# --- shared mailbox (pack "shared_mail") ----------------------------------------


async def test_shared_mailbox_reads_and_writes_use_that_mailbox(tmp_path: Path) -> None:
    granted = ("Mail.Read Mail.ReadWrite Mail.Send Mail.Read.Shared Mail.ReadWrite.Shared Mail.Send.Shared")
    app, graph, _, _ = await _env(tmp_path, allow_write=True, packs=["shared_mail"], grant=granted)
    box = {"mailbox": "Operacao@corp.com"}
    async with client(app) as c:
        for op, args in (("mail_search", {"folder": "inbox"}), ("mail_search", {}), ("mail_read", {"id": "AAA="}),
                         ("mail_folders", {}), ("mail_folders", {"parent": "archive"}), ("mail_draft", {"to": ["a@x.com"], "body": "b"}),
                         ("mail_send", {"to": ["a@x.com"], "body": "b"}),
                         ("mail_send", {"reply_to_id": "AAA=", "body": "b"}),
                         ("mail_forward", {"id": "AAA=", "to": ["a@x.com"]})):
            graph.urls.clear()
            r = await c.post(f"/internal/m365/{op}", headers=_w(), json={**args, **box})
            assert r.status_code == 200, (op, r.text)
            assert graph.urls and all(u.startswith(f"/users/{BOX}/") for u in graph.urls), (op, graph.urls)
        for op, args in (("mail_mark_read", {}), ("mail_flag", {}), ("mail_importance", {"importance": "high"}),
                         ("mail_move", {"folder": "archive"}), ("mail_delete", {})):
            graph.batched.clear()
            r = await c.post(f"/internal/m365/{op}", headers=_w(), json={"ids": ["AAA="], **args, **box})
            assert r.status_code == 200, (op, r.text)
            assert graph.batched and all(u.startswith(f"/users/{BOX}/") for _, u, _ in graph.batched), (op, graph.batched)
        graph.urls.clear()
        r = await c.post("/internal/m365/mail_search", headers=_w(), json={})
        assert r.status_code == 200 and all(u.startswith("/me/") for u in graph.urls)  # own mailbox as before


async def test_shared_mailbox_gates(tmp_path: Path) -> None:
    app, graph, master, _ = await _env(tmp_path)
    graph.urls.clear()  # the connect flow reads /me
    async with client(app) as c:
        async def post(op, **body):
            return await c.post(f"/internal/m365/{op}", headers=_w(), json=body)

        r = await post("mail_search", mailbox=BOX)
        assert r.status_code == 403 and r.json()["code"] == "pack_disabled"
        async with client(app, master) as m:
            await m.put("/admin/m365", json={"packs": ["shared_mail"]})
        r = await post("mail_search", mailbox=BOX)  # connected before the pack: must reconnect
        assert r.status_code == 403 and r.json()["code"] == "shared_not_granted"
        for op in ("mailbox_auto_reply_get", "mail_rules", "cal_list"):  # never falls back to /me
            r = await post(op, mailbox=BOX)
            assert r.status_code == 400 and r.json()["code"] == "mailbox_unsupported", (op, r.text)
        assert graph.urls == []


async def test_shared_mailbox_errors_hint_at_the_wrong_mailbox(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path, packs=["shared_mail"], grant="Mail.Read Mail.Read.Shared")
    async with client(app) as c:
        for status in (404, 403):
            graph.users_status = status
            r = await c.post("/internal/m365/mail_read", headers=_w(), json={"id": "AAA=", "mailbox": BOX})
            assert r.status_code == status and "SECRET" not in r.text
            assert "Full Access" in r.json()["error"]
            assert ("without `mailbox`" in r.json()["error"]) is (status == 404)


@pytest.mark.parametrize("bad", ["x@y.com/messages", "x@y.com?$top=1", "a b@y.com", "me", "x%2F@y.com", 7, "x@y.com/.."])
def test_shared_mailbox_address_cannot_inject(bad) -> None:
    from nexus_platform_server.m365_ops import OpError, mailbox_of

    with pytest.raises(OpError):
        mailbox_of({"mailbox": bad})


async def test_planner_buckets_assignees_update_and_checklist(tmp_path: Path) -> None:
    import json as _j

    app, graph, master, _ = await _env(tmp_path, allow_write=True, grant=PH3_GRANT, packs=["tasks"])
    async with client(app, master) as m:
        scopes = (await m.put("/admin/m365", json={"packs": ["tasks", "people"]})).json()["scopes"]
        assert scopes.count("User.ReadBasic.All") == 1
    async with client(app) as c:
        async def call(op: str, body: dict):
            return await c.post(f"/internal/m365/{op}", headers=_w(), json=body)

        assert (await call("planner_buckets", {"plan_id": "PL1"})).json()["buckets"] == [
            {"bucket_id": "B1", "name": "Em andamento"}]
        full = (await call("planner_details", {"task_id": "PT1"})).json()
        assert full["description"] == "antes" and [i["item_id"] for i in full["checklist"]] == ["C1", "C2"]

        r = await call("planner_create", {"plan_id": "PL1", "title": "N", "due": "2026-03-05",
                                          "priority": "urgent", "assignees": ["bob@x.com"]})
        assert r.status_code == 200
        sent = _j.loads(graph.writes[-1][2])
        assert sent["dueDateTime"] == "2026-03-05T12:00:00Z" and sent["priority"] == 1
        assert sent["assignments"]["U-BOB"]["orderHint"] == " !"

        r = await call("planner_update", {"task_id": "PT1", "progress": "in_progress", "bucket_id": "B1",
                                          "unassign": ["bob@x.com"]})
        assert r.status_code == 200 and graph.writes[-1][:2] == ("PATCH", "/planner/tasks/PT1")
        assert _j.loads(graph.writes[-1][2]) == {
            "percentComplete": 50, "bucketId": "B1", "assignments": {"U-BOB": None}}
        assert graph.seen[-1].headers["if-match"] == 'W/"etag1"'

        r = await call("planner_details_update", {"task_id": "PT1", "description": "depois",
                                                  "checklist_add": ["três"], "checklist_check": ["C1"],
                                                  "checklist_remove": ["C2"]})
        assert r.status_code == 200 and graph.writes[-1][:2] == ("PATCH", "/planner/tasks/PT1/details")
        sent = _j.loads(graph.writes[-1][2])
        assert sent["description"] == "depois" and sent["checklist"]["C1"]["isChecked"] is True
        assert sent["checklist"]["C2"] is None
        assert [v["title"] for k, v in sent["checklist"].items() if k not in ("C1", "C2")] == ["três"]
        assert graph.seen[-1].headers["if-match"] == 'W/"det1"'

        n = len(graph.writes)
        for op, bad in (("planner_update", {"task_id": "PT1"}),
                        ("planner_update", {"task_id": "PT1", "priority": "max"}),
                        ("planner_update", {"task_id": "PT1", "progress": "half"}),
                        ("planner_update", {"task_id": "PT1", "due": "amanhã"}),
                        ("planner_update", {"task_id": "PT1", "title": "ok", "assign": ["nobody@x.com"]}),
                        ("planner_update", {"task_id": "PT1", "assign": ["bob@x.com"], "unassign": ["bob@x.com"]}),
                        ("planner_create", {"plan_id": "PL1", "title": "N", "assignees": ["nobody@x.com"]}),
                        ("planner_details_update", {"task_id": "PT1"}),
                        ("planner_details_update", {"task_id": "PT1", "checklist_check": ["C9"]}),
                        ("planner_details_update", {"task_id": "PT1", "checklist_check": ["C1"],
                                                    "checklist_remove": ["C1"]})):
            assert (await call(op, bad)).status_code in (400, 404), (op, bad)
        assert len(graph.writes) == n


async def test_markdown_in_teams_mail_and_calendar(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=TEAMS_GRANT, packs=["teams"])
    async with client(app) as c:
        async def post(op: str, **body):
            return await c.post(f"/internal/m365/{op}", headers=_w(), json=body)

        assert (await post("teams_chat_send", chat_id="C1", body="**oi**", format="markdown")).status_code == 200
        assert _j.loads(graph.writes[-1][2]) == {"body": {"contentType": "html", "content": "<p><strong>oi</strong></p>"}}
        r = await post("teams_channel_send", team_id="T1", channel_id="H1", body="x", subject="Aviso")
        assert r.status_code == 200 and _j.loads(graph.writes[-1][2])["subject"] == "Aviso"
        n = len(graph.writes)
        for op, bad in (("teams_chat_send", {"chat_id": "C1", "body": "x", "subject": "no"}),
                        ("teams_chat_send", {"chat_id": "C1", "body": "x", "format": "html"})):
            assert (await post(op, **bad)).status_code == 400
        assert len(graph.writes) == n


async def test_markdown_mail_reply_and_forward_keep_the_quoted_history(tmp_path: Path) -> None:
    import json as _j

    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant=ALL_SCOPES)
    async with client(app) as c:
        async def post(op: str, **body):
            return await c.post(f"/internal/m365/{op}", headers=_w(), json=body)

        assert (await post("mail_send", to=["a@x.com"], body="# T", format="markdown")).status_code == 200
        assert _j.loads(graph.writes[-1][2])["message"]["body"] == {"contentType": "HTML", "content": "<h1>T</h1>"}

        graph.writes.clear()
        r = await post("mail_send", reply_to_id="M1", reply_all=True, body="**ok**", format="markdown")
        assert r.status_code == 200 and r.json() == {"ok": True, "sent": True, "reply": "replyAll"}
        assert [(m, p) for m, p, _ in graph.writes] == [
            ("POST", "/me/messages/M1/createReplyAll"), ("PATCH", "/me/messages/DRAFT2"),
            ("POST", "/me/messages/DRAFT2/send")]
        assert _j.loads(graph.writes[1][2])["body"]["content"] == (
            "<html><body lang=pt><div><p><strong>ok</strong></p></div><br><hr>quoted</body></html>")

        graph.writes.clear()
        r = await post("mail_forward", id="M1", to=["b@x.com"], body="_veja_", format="markdown")
        assert r.status_code == 200 and graph.writes[0][1] == "/me/messages/M1/createForward"
        assert _j.loads(graph.writes[0][2])["toRecipients"][0]["emailAddress"]["address"] == "b@x.com"

        graph.writes.clear()  # without format, the direct path is unchanged
        assert (await post("mail_send", reply_to_id="M1", body="ok")).status_code == 200
        assert [p for _, p, _ in graph.writes] == ["/me/messages/M1/reply"]

        r = await post("cal_create", subject="S", start="2026-01-05T10:00:00", end="2026-01-05T11:00:00",
                       body="**b**", format="markdown")
        assert r.status_code == 200 and _j.loads(graph.writes[-1][2])["body"]["contentType"] == "HTML"


async def test_markdown_reply_needs_the_draft_scope(tmp_path: Path) -> None:
    app, graph, _, _ = await _env(tmp_path, allow_write=True, grant="offline_access Mail.Send Mail.Read")
    async with client(app) as c:
        r = await c.post("/internal/m365/mail_send", headers=_w(),
                         json={"reply_to_id": "M1", "body": "x", "format": "markdown"})
        assert r.status_code == 403 and r.json()["code"] == "write_not_granted" and graph.writes == []
