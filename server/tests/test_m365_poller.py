# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 poller for workflow triggers: declaration route, mail/calendar events,
cursors, delivery failures and eligibility. Fake IdP/Graph via MockTransport."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote, urlparse

import httpx
import pytest

from enterprise_fakes import GRAPH, client, install_transport, make_user
from nexus_platform_server import m365_poller
from nexus_platform_server.m365_poller import M365Poller
from test_m365 import _connect, _setup

T0 = dt.datetime(2026, 1, 1, 12, 0, 0, tzinfo=dt.UTC)


def _z(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


BOX = "operacao@corp.com"


class FakeGraph:
    def __init__(self) -> None:
        self.urls: list[str] = []
        self.mail: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.seen: list[str] = []
        self.sent: list[dict[str, Any]] = []
        self.msgs: dict[str, list[dict[str, Any]]] = {}  # "chat:C1" / "chan:T1:H1" -> messages
        self.delta: list[dict[str, Any]] = []  # pending drive changes, consumed by the next delta call
        self.delta_calls = 0
        self.fail_delta = False
        self.pages: dict[str, tuple[int, dict[str, Any]]] = {}  # delta token -> (status, body), wins
        self.fail_mail = False
        self.folders: dict[str, dict[str, Any]] = {}  # folder id -> driveItem
        self.fail_folders = False
        self.site_fail: dict[str, int] = {}  # path -> status
        self.children: dict[str, list[dict[str, Any]]] = {}  # "root" / folder id -> children (paged by 2)

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = unquote(str(request.url))
        if url.startswith(GRAPH):
            self.urls.append(url.removeprefix(GRAPH))
            if f"/users/{BOX}/" in url:  # a shared mailbox answers like the user's own
                request = httpx.Request(request.method, url.replace(f"/users/{BOX}/", "/me/"),
                                        headers=request.headers, content=request.content)
        return self._handle(request)

    def _handle(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url)
        if not url.startswith(GRAPH):
            return None
        self.seen.append(unquote(url))
        path = urlparse(url).path
        if path.endswith("/delta") and request.url.params.get("token") in self.pages:
            status, body = self.pages[request.url.params["token"]]
            return httpx.Response(status, json=body)
        if path.endswith("/me/mailFolders/inbox/messages"):
            if self.fail_mail:
                return httpx.Response(500, json={})
            return httpx.Response(200, json={"value": sorted(self.mail, key=lambda m: m["receivedDateTime"])})
        if path.endswith("/me/mailFolders/sentitems/messages"):
            return httpx.Response(200, json={"value": sorted(self.sent, key=lambda m: m["sentDateTime"])})
        if path == "/v1.0/me":
            return httpx.Response(200, json={"id": "ME"})
        if "/chats/" in path and path.endswith("/messages"):
            return httpx.Response(200, json={"value": self.msgs.get("chat:" + path.split("/chats/")[1].split("/")[0], [])})
        if "/channels/" in path and path.endswith("/messages"):
            t = path.split("/teams/")[1].split("/")[0]
            c = path.split("/channels/")[1].split("/")[0]
            return httpx.Response(200, json={"value": self.msgs.get(f"chan:{t}:{c}", [])})
        if path.endswith("/root/delta") and request.url.params.get("token") == "latest":
            self.delta_calls += 1
            return httpx.Response(200, json={"value": [], "@odata.deltaLink": f"{GRAPH}/drives/D1/root/delta?token=T0"})
        if "/root/delta" in path or path.endswith("/delta"):
            if self.fail_delta:
                return httpx.Response(500, json={})
            token = str(request.url.params.get("token"))
            if token == "T0":
                return httpx.Response(200, json={"value": self.delta[:2], "@odata.nextLink": f"{GRAPH}/drives/D1/root/delta?token=P2"})
            if token == "P2":
                return httpx.Response(200, json={"value": self.delta[2:], "@odata.deltaLink": f"{GRAPH}/drives/D1/root/delta?token=T1"})
            return httpx.Response(200, json={"value": [], "@odata.deltaLink": f"{GRAPH}/drives/D1/root/delta?token={token}"})
        if path.endswith("/children"):
            rows = self.children.get(path.split("/")[-2], [])
            skip = int(request.url.params.get("skip") or 0)
            more = {"@odata.nextLink": f"{GRAPH}{path[5:]}?skip={skip + 2}"} if skip + 2 < len(rows) else {}
            return httpx.Response(200, json={"value": rows[skip:skip + 2], **more})
        if "/items/" in path:
            if self.fail_folders:
                return httpx.Response(500, json={})
            f = self.folders.get(path.split("/items/")[1])
            return httpx.Response(200, json=f) if f else httpx.Response(404, json={})
        if self.site_fail.get(path):
            return httpx.Response(self.site_fail[path], headers={"request-id": "req-9", "retry-after": "0"},
                                  json={"error": {"code": "generalException", "message": "SECRET body"}})
        if path == "/v1.0/me/followedSites":
            return httpx.Response(200, json={"value": [
                {"id": "S2", "displayName": "HR", "webUrl": "https://c.sharepoint.com/sites/hr"},
                {"id": "P1", "displayName": "Me", "webUrl": "https://c-my.sharepoint.com/personal/me"}]})
        if path == "/v1.0/search/query":
            return httpx.Response(200, json={"value": [{"hitsContainers": [{"hits": [
                {"hitId": "S2", "resource": {"id": "S2", "displayName": "HR", "webUrl": "https://c.sharepoint.com/sites/hr"}},
                {"hitId": "S3", "resource": {"name": "Ops", "webUrl": "https://c.sharepoint.com/sites/ops"}}]}]}]})
        if path.startswith("/v1.0/sites/c.sharepoint.com:/"):
            return httpx.Response(200, json={"id": "S4", "displayName": "Pasted", "webUrl": "https://c.sharepoint.com" + path.split(":", 1)[1]})
        if path == "/v1.0/sites":
            return httpx.Response(200, json={"value": [{"id": "S1", "displayName": "Legal", "webUrl": "https://sp/legal"}]})
        if path == "/v1.0/sites/S1/drives":
            if "page=2" in url:
                return httpx.Response(200, json={"value": [{"id": "D2", "name": "Archive"}]})
            return httpx.Response(200, json={"value": [{"id": "D1", "name": "Documents"}],
                                             "@odata.nextLink": f"{GRAPH}/sites/S1/drives?page=2"})
        if path == "/v1.0/drives/DENIED":
            return httpx.Response(401, json={"error": "SECRET"})
        if path.endswith("/me/calendarView"):
            return httpx.Response(200, json={"value": self.events})
        return httpx.Response(404, json={})


def _mail(mid: str, at: dt.datetime, **kw: Any) -> dict[str, Any]:
    return {
        "id": mid, "subject": kw.get("subject", f"Subject {mid}"),
        "from": {"emailAddress": {"name": "Bob", "address": "bob@x.com"}},
        "receivedDateTime": _z(at), "isRead": False, "hasAttachments": True, "importance": "High",
        "conversationId": "C1", "bodyPreview": "SECRET BODY", "body": {"content": "SECRET BODY"},
    }


def _event(eid: str, start: dt.datetime, **kw: Any) -> dict[str, Any]:
    return {
        "id": eid, "subject": f"Meet {eid}", "start": {"dateTime": start.strftime("%Y-%m-%dT%H:%M:%S.0000000")},
        "end": {"dateTime": (start + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.0000000")},
        "location": {"displayName": "Room 1"}, "organizer": {"emailAddress": {"name": "Org", "address": "o@x.com"}},
        "isAllDay": kw.get("all_day", False), "isCancelled": kw.get("cancelled", False), "isOnlineMeeting": True,
    }


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> dt.datetime:
        return self.now


async def _env(tmp_path: Path, status: int = 202):
    app, idp, master = await _setup(tmp_path)
    graph = FakeGraph()
    install_transport(app, graph.handle, idp.handle)
    p = app.state.platform
    # workflow triggers need BOTH flags (the group must be able to run workflows too)
    p.store.create_plan("m365wf", "M365 wf", None, 25, 0, 20, "pool",
                        json.dumps({"can_m365": True, "can_workflows": True}))
    user = await make_user(app, master, "ana@corp.com", "m365wf")
    await _connect(app, user)
    uid = p.enterprise.estore._all("SELECT user_id FROM m365_tokens")[0]["user_id"]
    p.supervisor._workers[uid] = SimpleNamespace(token="inst-ana", user_id=uid, proc=SimpleNamespace(poll=lambda: None))
    delivered: list[tuple[str, dict[str, Any]]] = []
    result = {"status": status}

    async def deliver(user_id: str, body: dict[str, Any]) -> int:
        if result["status"] in (200, 202):
            delivered.append((user_id, body))
        return result["status"]

    clock = Clock()
    poller = M365Poller(p.enterprise, deliver, clock=clock)
    return app, graph, uid, poller, delivered, clock, result


def _w() -> dict[str, str]:
    return {"Authorization": "Bearer inst-ana"}


async def test_declaration_route_validates_and_stores(tmp_path: Path) -> None:
    app, _, uid, _, _, _, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    async with client(app) as c:
        r = await c.put("/internal/m365/triggers", headers=_w(), json={"wants": [
            {"event": "mail.received"}, {"event": "calendar.upcoming", "minutes_before": 15},
            {"event": "mail.received"},
        ]})
        assert r.status_code == 200 and r.json()["wants"] == 2
        assert estore.m365_list_wants() == [(uid, [{"event": "mail.received"},
                                                   {"event": "calendar.upcoming", "minutes_before": 15}])]
        for bad in ([{"event": "drive.changed"}], [{"event": "calendar.upcoming", "minutes_before": 0}],
                    [{"event": "calendar.upcoming", "minutes_before": True}], "x"):
            r = await c.put("/internal/m365/triggers", headers=_w(), json={"wants": bad})
            assert r.status_code == 422, bad
        assert (await c.put("/internal/m365/triggers", json={"wants": []})).status_code in (401, 403)
        assert (await c.put("/internal/m365/triggers", headers=_w(), json={"wants": []})).status_code == 200
        assert estore.m365_list_wants() == []  # nothing wanted: row and cursors gone


async def test_mail_first_pass_only_records_then_new_mail_once(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    graph.mail = [_mail("OLD1", T0 - dt.timedelta(hours=3))]
    estore.m365_set_wants(uid, [{"event": "mail.received"}])
    await poller.poll_all()
    assert delivered == [] and estore.m365_get_cursor(uid, "mail") is not None  # old mail never replays
    clock.now = T0 + dt.timedelta(minutes=5)
    graph.mail.append(_mail("NEW1", T0 + dt.timedelta(minutes=2), subject="Invoice"))
    await poller.poll_all()
    assert len(delivered) == 1
    body = delivered[0][1]
    assert body["event"] == "mail.received" and body["idempotency_key"].startswith("mail:")
    p = body["payload"]
    assert p["id"] == "NEW1" and p["subject"] == "Invoice" and p["from_address"] == "bob@x.com"
    assert p["importance"] == "high" and p["has_attachments"] is True
    assert "SECRET BODY" not in str(body)  # metadata only: never body or preview
    clock.now += dt.timedelta(minutes=5)
    await poller.poll_all()
    assert len(delivered) == 1  # already seen: not delivered (nor the worker woken) again


async def test_mail_failed_delivery_is_retried_next_pass(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, result = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "mail.received"}])
    await poller.poll_all()  # first pass
    clock.now = T0 + dt.timedelta(minutes=5)
    graph.mail.append(_mail("M1", T0 + dt.timedelta(minutes=1)))
    result["status"] = 503  # worker not accepting
    await poller.poll_all()
    assert delivered == []
    result["status"] = 202
    clock.now += dt.timedelta(minutes=5)
    await poller.poll_all()
    assert [d[1]["payload"]["id"] for d in delivered] == ["M1"]


async def test_calendar_upcoming_fires_once_never_early(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "calendar.upcoming", "minutes_before": 10}])
    graph.events = [
        _event("SOON", T0 + dt.timedelta(minutes=8)), _event("LATER", T0 + dt.timedelta(minutes=30)),
        _event("CANC", T0 + dt.timedelta(minutes=5), cancelled=True),
        _event("ALLDAY", T0 + dt.timedelta(minutes=6), all_day=True),
        _event("PAST", T0 - dt.timedelta(minutes=5)),
    ]
    await poller.poll_all()
    assert [d[1]["payload"]["id"] for d in delivered] == ["SOON"]
    p = delivered[0][1]["payload"]
    assert p["minutes_before"] == 10 and p["is_online"] is True and p["location"] == "Room 1"
    assert p["start"] == _z(T0 + dt.timedelta(minutes=8)) and p["organizer"] == "o@x.com"
    clock.now += dt.timedelta(minutes=5)  # LATER is now 25 min away: still not 10
    await poller.poll_all()
    assert len(delivered) == 1
    clock.now += dt.timedelta(minutes=15)  # LATER is 10 min away
    graph.events = [_event("LATER", T0 + dt.timedelta(minutes=30))]
    await poller.poll_all()
    assert [d[1]["payload"]["id"] for d in delivered] == ["SOON", "LATER"]
    await poller.poll_all()
    assert len(delivered) == 2  # no duplicate for the same occurrence


async def test_group_without_workflows_flag_is_not_eligible(tmp_path: Path) -> None:
    app, _, uid, poller, _, _, _ = await _env(tmp_path)
    p = app.state.platform
    assert poller._eligible(uid) is True
    p.store.create_user("u-nowf", "o@corp.com", "hash", "user", "m365", "/tmp/u-nowf")  # plan: can_m365, no can_workflows
    assert poller._eligible("u-nowf") is False


async def test_nothing_polled_when_not_eligible(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    p = app.state.platform
    p.enterprise.estore.m365_set_wants(uid, [{"event": "mail.received"}])
    graph.mail = [_mail("M1", T0 + dt.timedelta(minutes=1))]
    p.enterprise.estore.set_user_status(uid, "disabled")
    seen_before = len(graph.seen)
    await poller.poll_all()
    assert delivered == [] and len(graph.seen) == seen_before
    assert p.enterprise.estore.m365_list_wants() == []  # disabling the account forgets the declaration


async def test_disconnect_resets_cursors_but_keeps_declaration(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "mail.received"}])
    await poller.poll_all()
    assert estore.m365_get_cursor(uid, "mail") is not None
    estore.m365_delete_token(uid)
    assert estore.m365_get_cursor(uid, "mail") is None and estore.m365_list_wants()


def _sent(mid: str, at: dt.datetime, to: tuple[str, ...] = ("cli@corp.com",)) -> dict[str, Any]:
    return {"id": mid, "subject": f"Proposta {mid}", "sentDateTime": _z(at), "hasAttachments": False,
            "conversationId": "C9", "toRecipients": [{"emailAddress": {"name": "X", "address": a}} for a in to],
            "body": {"content": "SECRET BODY"}, "bodyPreview": "SECRET BODY"}


def _tmsg(mid: str, at: dt.datetime, *, user: str = "u-ana", name: str = "Ana", mentions: tuple[str, ...] = (),
          kind: str = "message", deleted: bool = False) -> dict[str, Any]:
    return {"id": mid, "messageType": kind, "createdDateTime": _z(at), "importance": "normal",
            "deletedDateTime": _z(at) if deleted else None, "attachments": [],
            "from": {"user": {"id": user, "displayName": name}},
            "mentions": [{"mentioned": {"user": {"id": m}}} for m in mentions],
            "body": {"content": "SECRET BODY"}}


async def test_declaration_accepts_the_new_events_and_validates_targets(tmp_path: Path) -> None:
    app, _, uid, _, _, _, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    async with client(app) as c:
        ok = [{"event": "mail.sent"}, {"event": "teams.message", "chat_id": "19:abc@thread.v2"},
              {"event": "teams.message", "team_id": "T1", "channel_id": "19:c@thread.tacv2"},
              {"event": "file.changed", "drive_id": "b!AbC-d"}, {"event": "file.changed", "drive_id": "me"}]
        r = await c.put("/internal/m365/triggers", headers=_w(), json={"wants": ok})
        assert r.status_code == 200 and r.json()["wants"] == 5
        assert estore.m365_list_wants()[0][1][1] == {"event": "teams.message", "chat_id": "19:abc@thread.v2"}
        for bad in ([{"event": "teams.message"}], [{"event": "teams.message", "team_id": "T"}],
                    [{"event": "teams.message", "chat_id": 5}], [{"event": "file.changed"}],
                    [{"event": "file.changed", "drive_id": "a\nb"}], [{"event": "file.changed", "drive_id": ""}]):
            r = await c.put("/internal/m365/triggers", headers=_w(), json={"wants": bad})
            assert r.status_code == 422, bad


async def test_mail_sent_delivers_metadata_once_and_never_replays(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    graph.sent = [_sent("OLD", T0 - dt.timedelta(hours=2))]
    estore.m365_set_wants(uid, [{"event": "mail.sent"}])
    await poller.poll_all()
    assert delivered == [] and estore.m365_get_cursor(uid, "mail_sent") is not None
    clock.now = T0 + dt.timedelta(minutes=5)
    graph.sent.append(_sent("S1", T0 + dt.timedelta(minutes=2), to=("a@corp.com", "b@x.com")))
    await poller.poll_all()
    assert len(delivered) == 1
    body = delivered[0][1]
    assert body["event"] == "mail.sent" and body["idempotency_key"].startswith("sent:")
    assert body["payload"]["to"] == ["a@corp.com", "b@x.com"] and body["payload"]["to_count"] == 2
    assert "SECRET BODY" not in str(body)
    clock.now += dt.timedelta(minutes=5)
    await poller.poll_all()
    assert len(delivered) == 1
    # the inbox stream is independent: declaring only mail.sent never reads the Inbox
    assert not any("/inbox/" in u for u in graph.seen)


async def test_teams_needs_the_admin_pack_and_only_polls_declared_chats(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    p = app.state.platform
    estore = p.enterprise.estore
    wants = [{"event": "teams.message", "chat_id": "C1"}, {"event": "teams.message", "team_id": "T1", "channel_id": "H1"}]
    estore.m365_set_wants(uid, wants)
    await poller.poll_all()
    assert not any("/chats/" in u or "/channels/" in u for u in graph.seen)  # pack off: nothing is read
    estore.set_setting("m365", {**estore.get_setting("m365"), "packs": ["teams"]})
    await poller.poll_all()  # first pass records "now" for both
    assert delivered == [] and estore.m365_get_cursor(uid, "teams:chat:C1") is not None
    assert estore.m365_get_cursor(uid, "teams:channel:T1:H1") is not None
    clock.now = T0 + dt.timedelta(minutes=5)
    graph.msgs["chat:C1"] = [
        _tmsg("m3", T0 + dt.timedelta(minutes=3), user="ME", name="Eu"),       # own message
        _tmsg("m2", T0 + dt.timedelta(minutes=2), mentions=("ME",)),
        _tmsg("m1", T0 + dt.timedelta(minutes=1), kind="systemEventMessage"),   # not a message
        _tmsg("m0", T0 + dt.timedelta(minutes=1), deleted=True),
    ]
    graph.msgs["chan:T1:H1"] = [_tmsg("m2", T0 + dt.timedelta(minutes=2), name="Bob")]  # same id as in the chat!
    await poller.poll_all()
    got = {(d[1]["payload"].get("chat_id") or d[1]["payload"].get("channel_id"), d[1]["payload"]["id"]): d[1]["payload"]
           for d in delivered}
    assert set(got) == {("C1", "m3"), ("C1", "m2"), ("H1", "m2")}  # ids are only unique per chat/channel
    assert got[("C1", "m3")]["from_me"] is True and got[("C1", "m2")]["from_me"] is False
    assert got[("C1", "m2")]["mentions_me"] is True and got[("H1", "m2")]["mentions_me"] is False
    assert got[("C1", "m2")]["from_name"] == "Ana" and "SECRET BODY" not in str([d[1] for d in delivered])
    keys = {d[1]["idempotency_key"] for d in delivered}
    assert len(keys) == 3  # same message id in two places -> different keys
    n = len(delivered)
    clock.now += dt.timedelta(minutes=5)
    await poller.poll_all()
    assert len(delivered) == n  # nothing is delivered twice (system/deleted ones are remembered too)


async def test_teams_failed_delivery_is_retried(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, result = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.set_setting("m365", {**estore.get_setting("m365"), "packs": ["teams"]})
    estore.m365_set_wants(uid, [{"event": "teams.message", "chat_id": "C1"}])
    await poller.poll_all()
    clock.now = T0 + dt.timedelta(minutes=5)
    graph.msgs["chat:C1"] = [_tmsg("m1", T0 + dt.timedelta(minutes=1))]
    result["status"] = 503
    await poller.poll_all()
    assert delivered == []
    result["status"] = 202
    clock.now += dt.timedelta(minutes=5)
    await poller.poll_all()
    assert [d[1]["payload"]["id"] for d in delivered] == ["m1"]


def _file(fid: str, name: str, *, by: str = "u-bob", deleted: bool = False, folder: bool = False) -> dict[str, Any]:
    it: dict[str, Any] = {"id": fid, "name": name, "size": 10, "webUrl": f"https://sp/{fid}", "cTag": "c1",
                          "lastModifiedDateTime": "2026-01-01T12:03:00Z",
                          "lastModifiedBy": {"user": {"id": by, "displayName": "Bob"}}}
    if deleted:
        it["deleted"] = {}
    if folder:
        it["folder"] = {}
    return it


async def test_file_changed_uses_the_delta_feed(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, result = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "file.changed", "drive_id": "D1"}])
    await poller.poll_all()  # first pass: token=latest, nothing is replayed
    assert delivered == [] and graph.delta_calls == 1
    assert "T0" in estore.m365_get_cursor(uid, "files:D1")["link"]
    graph.delta = [_file("F1", "Plano.xlsx"), _file("D", "Pasta", folder=True),
                   _file("F2", "Velho.docx", deleted=True), _file("F3", "Meu.txt", by="ME")]
    clock.now = T0 + dt.timedelta(minutes=5)
    result["status"] = 503  # worker down: the delta link must NOT advance
    await poller.poll_all()
    assert delivered == [] and "T0" in estore.m365_get_cursor(uid, "files:D1")["link"]
    result["status"] = 202
    clock.now += dt.timedelta(minutes=5)
    await poller.poll_all()  # follows nextLink, folders are skipped, link advances
    pay = {d[1]["payload"]["id"]: d[1]["payload"] for d in delivered}
    assert set(pay) == {"F1", "F2", "F3"}
    assert pay["F1"]["change"] == "changed" and pay["F1"]["kind"] == "modified" and pay["F1"]["by_me"] is False and pay["F1"]["modified_by"] == "Bob"
    assert pay["F2"]["change"] == "deleted" and pay["F3"]["by_me"] is True
    assert "T1" in estore.m365_get_cursor(uid, "files:D1")["link"]
    n = len(delivered)
    graph.delta = []
    clock.now += dt.timedelta(minutes=5)
    await poller.poll_all()
    assert len(delivered) == n  # the feed is consumed


async def test_file_delta_error_keeps_the_cursor(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "file.changed", "drive_id": "D1"}])
    await poller.poll_all()
    before = estore.m365_get_cursor(uid, "files:D1")
    graph.fail_delta = True
    await poller.poll_all()  # a Graph failure must not lose or reset the position
    assert estore.m365_get_cursor(uid, "files:D1") == before and delivered == []


def _in(it: dict[str, Any], parent: str, created: str = "") -> dict[str, Any]:
    return {**it, "parentReference": {"id": parent}, **({"createdDateTime": created} if created else {})}


async def _file_env(tmp_path: Path):
    app, graph, uid, poller, delivered, clock, result = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "file.changed", "drive_id": "D1"}])
    await poller.poll_all()  # T0: start from now

    async def step(*changes: dict[str, Any]) -> list[dict[str, Any]]:
        """One poll 5 minutes later with these pending changes -> the payloads it delivered."""
        cur = estore.m365_get_cursor(uid, "files:D1")
        estore.m365_put_cursor(uid, "files:D1", {**cur, "link": f"{GRAPH}/drives/D1/root/delta?token=T0"})
        graph.delta, n = list(changes), len(delivered)
        clock.now += dt.timedelta(minutes=5)
        await poller.poll_all()
        return [d[1]["payload"] for d in delivered[n:]]

    return estore, graph, uid, step, result


async def test_file_kind_created_modified_deleted(tmp_path: Path) -> None:
    estore, _, uid, step, result = await _file_env(tmp_path)
    new = _in(_file("N", "new.docx"), "", "2026-01-01T12:02:00Z")
    old = _in(_file("O", "old.docx"), "", "2025-06-01T00:00:00Z")
    gone = _in(_file("G", "", deleted=True), "", "2026-01-01T12:02:00Z")
    result["status"] = 503
    assert await step(new) == []
    result["status"] = 202  # a refused pass must not turn "created" into "modified" on the retry
    got = {p["id"]: (p["kind"], p["change"]) for p in await step(new, old, gone)}
    assert got == {"N": ("created", "changed"), "O": ("modified", "changed"), "G": ("deleted", "deleted")}
    edited = {**new, "lastModifiedDateTime": "2026-01-01T12:12:00Z"}
    assert [p["kind"] for p in await step(edited)] == ["modified"]  # created only once
    late = _in(_file("L", "late.docx"), "", "2026-01-01T12:13:00Z")  # before the last pass, shown late
    assert [p["kind"] for p in await step(late)] == ["created"]
    for _ in range(3):
        await step()
    assert estore.m365_get_cursor(uid, "files:D1")["created"] == {}  # the memory is bounded


async def test_file_created_before_the_trigger_existed_is_modified(tmp_path: Path) -> None:
    estore, _, uid, step, _ = await _file_env(tmp_path)
    assert [p["kind"] for p in await step(_in(_file("B", "b"), "", "2026-01-01T11:58:00Z"))] == ["modified"]
    # a cursor saved by an older version (link only) keeps working
    estore.m365_put_cursor(uid, "files:D1", {"link": "x"})
    assert [p["kind"] for p in await step(_in(_file("C", "c"), "", "2026-01-01T12:07:00Z"))] == ["modified"]
    assert [p["kind"] for p in await step(_in(_file("E", "e"), "", "2026-01-01T12:12:00Z"))] == ["created"]


async def test_file_folder_is_resolved_from_the_parent(tmp_path: Path) -> None:
    estore, graph, uid, step, _ = await _file_env(tmp_path)
    graph.folders = {
        "R": {"id": "R", "name": "root", "root": {}},
        "A": {"id": "A", "name": "2026", "parentReference": {"path": "/drives/D1/root:/Contratos%20%26%20Atas"}},
        "T": {"id": "T", "name": "Top", "parentReference": {"path": "/drives/D1/root:"}},
    }
    graph.seen.clear()
    got = {p["id"]: p.get("folder") for p in await step(
        _in(_file("1", "a"), "A"), _in(_file("2", "b"), "A"), _in(_file("3", "c"), "R"),
        _in(_file("4", "d"), "T"), _in(_file("5", "e", deleted=True), "GONE"))}
    assert got == {"1": "Contratos & Atas/2026", "2": "Contratos & Atas/2026", "3": "", "4": "Top", "5": None}
    assert sum("/items/A" in u for u in graph.seen) == 1  # one lookup per folder
    graph.fail_folders = True
    assert await step(_in(_file("6", "f"), "A")) == []  # Graph failure: nothing is lost, retried later
    graph.fail_folders = False
    assert [p["id"] for p in await step(_in(_file("6", "f"), "A"))] == ["6"]


async def test_browse_sites_libraries_and_folders(tmp_path: Path) -> None:
    app, idp, master = await _setup(tmp_path)
    graph = FakeGraph()
    graph.children = {"root": [{"id": "A", "name": "Contracts", "folder": {}}, {"id": "x", "name": "SECRET.docx"},
                               {"id": "B", "name": "HR", "folder": {}}], "A": []}
    install_transport(app, graph.handle, idp.handle)
    store = app.state.platform.store
    store.create_plan("m365on", "on", None, 25, 0, 20, "pool", json.dumps({"can_m365": True}))
    store.create_plan("m365off", "off", None, 25, 0, 20, "pool", json.dumps({"can_m365": False}))
    ana = await make_user(app, master, "ana@corp.com", "m365on")
    bob = await make_user(app, master, "bob@corp.com", "m365off")
    async with client(app) as c:
        assert (await c.get("/m365/browse/sites?q=x")).status_code == 401
    async with client(app, bob) as c:
        assert (await c.get("/m365/browse/sites?q=x")).status_code == 403
    async with client(app, ana) as c:
        r = await c.get("/m365/browse/sites?q=x")
        assert r.status_code == 409 and "m365_not_connected" in r.text
    await _connect(app, ana)
    async with client(app, ana) as c:
        assert (await c.get("/m365/browse/sites?q=legal")).json()["sites"][0]["site_id"] == "S1"
        assert (await c.get("/m365/browse/drives?site_id=S1")).json()["drives"] == [
            {"drive_id": "D1", "name": "Documents", "link": None}, {"drive_id": "D2", "name": "Archive", "link": None}]
        r = (await c.get("/m365/browse/folders?drive_id=D1")).json()
        assert r == {"folders": [{"item_id": "A", "name": "Contracts"}, {"item_id": "B", "name": "HR"}], "truncated": False}
        assert (await c.get("/m365/browse/folders?drive_id=me&item_id=A")).json()["folders"] == []
        for bad in ("drives", "folders", "folders?drive_id=a%0Ab"):
            assert (await c.get(f"/m365/browse/{bad}")).status_code == 400, bad
        assert (await c.get("/m365/browse/mail")).status_code == 422
        r = await c.get("/m365/browse/drive?drive_id=DENIED")  # Graph's 401 must not sign the user out
        assert r.status_code == 409 and "SECRET" not in r.text


async def _picker(tmp_path: Path) -> tuple[Any, FakeGraph, dict[str, Any]]:
    app, idp, master = await _setup(tmp_path)
    graph = FakeGraph()
    install_transport(app, graph.handle, idp.handle)
    app.state.platform.store.create_plan("m365on", "on", None, 25, 0, 20, "pool", json.dumps({"can_m365": True}))
    ana = await make_user(app, master, "ana@corp.com", "m365on")
    await _connect(app, ana)
    return app, graph, ana


async def test_browse_sites_lists_before_any_search(tmp_path: Path) -> None:
    app, graph, ana = await _picker(tmp_path)
    async with client(app, ana) as c:
        sites = (await c.get("/m365/browse/sites")).json()["sites"]
        assert [(s["site_id"], s["name"]) for s in sites] == [("S2", "HR"), ("S3", "Ops")]  # merged, no personal site
        graph.site_fail = {"/v1.0/me/followedSites": 500}
        assert len((await c.get("/m365/browse/sites")).json()["sites"]) == 2
        graph.site_fail = {"/v1.0/search/query": 403}
        assert [s["site_id"] for s in (await c.get("/m365/browse/sites")).json()["sites"]] == ["S2"]


async def test_browse_sites_survives_a_failing_search(tmp_path: Path, caplog: Any) -> None:
    app, graph, ana = await _picker(tmp_path)
    caplog.set_level("INFO")
    graph.site_fail = {"/v1.0/sites": 502}
    async with client(app, ana) as c:
        assert len((await c.get("/m365/browse/sites?q=operational")).json()["sites"]) == 2
        assert "status=502 code=generalException request-id=req-9" in caplog.text
        graph.site_fail["/v1.0/search/query"] = 503
        r = await c.get("/m365/browse/sites?q=operational")
    # 503, never 502: an edge proxy would replace the body and hide the code
    assert r.status_code == 503 and r.json()["code"] == "m365_unavailable"
    assert r.json()["params"] == {"request_id": "req-9"}
    ours = "\n".join(rec.getMessage() for rec in caplog.records if rec.name.startswith("nexus_platform_server"))
    assert "SECRET" not in r.text + ours and "operational" not in ours


@pytest.mark.parametrize(("graph_status", "status", "code"), [
    (401, 409, "m365_browse_denied"), (403, 403, "m365_browse_denied"), (429, 429, "m365_busy")])
async def test_browse_error_codes(tmp_path: Path, graph_status: int, status: int, code: str) -> None:
    app, graph, ana = await _picker(tmp_path)
    graph.site_fail = {"/v1.0/sites": graph_status, "/v1.0/search/query": graph_status}
    async with client(app, ana) as c:
        r = await c.get("/m365/browse/sites?q=x")
    assert (r.status_code, r.json()["code"]) == (status, code)


async def test_browse_sites_accepts_a_pasted_link(tmp_path: Path) -> None:
    app, graph, ana = await _picker(tmp_path)
    async with client(app, ana) as c:
        r = await c.get("/m365/browse/sites", params={"q": "https://c.sharepoint.com/sites/Legal/Shared%20Documents/x.docx?web=1"})
    assert r.json()["sites"][0]["site_id"] == "S4"
    assert any(u.endswith("/sites/c.sharepoint.com:/sites/Legal") for u in graph.seen)


async def test_oversized_mail_never_blocks_the_next_ones(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "mail.received"}])
    await poller.poll_all()
    clock.now += dt.timedelta(minutes=5)
    graph.mail = [_mail("huge", clock.now - dt.timedelta(minutes=2), subject="é" * 5000),
                  _mail("next", clock.now - dt.timedelta(minutes=1))]
    tried: list[dict[str, Any]] = []

    async def too_large(_uid: str, body: dict[str, Any]) -> int:
        tried.append(body["payload"])
        return 413  # permanent: retrying the same event can never succeed

    poller._deliver = too_large
    await poller.poll_all()
    assert [p["id"] for p in tried] == ["huge", "next"] and len(tried[0]["subject"]) == 300
    await poller.poll_all()
    assert len(tried) == 2


async def test_turning_one_trigger_off_and_on_does_not_replay(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    mail, sent = {"event": "mail.received"}, {"event": "mail.sent"}
    estore.m365_set_wants(uid, [mail, sent])
    await poller.poll_all()
    estore.m365_set_wants(uid, [sent])  # the user turns off only the received-mail workflow
    clock.now += dt.timedelta(hours=2)
    graph.mail = [_mail("while-off", clock.now - dt.timedelta(minutes=10))]
    graph.sent = [_sent("s1", clock.now)]
    await poller.poll_all()
    estore.m365_set_wants(uid, [mail, sent])
    await poller.poll_all()
    assert [b["payload"]["id"] for _u, b in delivered] == ["s1"]  # and the other feed is untouched
    clock.now += dt.timedelta(minutes=5)
    graph.mail.append(_mail("after", clock.now))
    await poller.poll_all()
    assert [b["payload"]["id"] for _u, b in delivered] == ["s1", "after"]


async def test_every_resource_still_wanted_keeps_its_cursor(tmp_path: Path) -> None:
    app, _, uid, _, _, _, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    wants = {
        "mail": {"event": "mail.received"}, "mail_sent": {"event": "mail.sent"},
        "calendar": {"event": "calendar.upcoming", "minutes_before": 10}, "files:D1": {"event": "file.changed", "drive_id": "D1"},
        "teams:chat:C1": {"event": "teams.message", "chat_id": "C1"},
        "teams:channel:T1:H1": {"event": "teams.message", "team_id": "T1", "channel_id": "H1"},
    }
    for resource in wants:
        estore.m365_put_cursor(uid, resource, {"t": "x"})
    estore.m365_put_cursor(uid, "files:OTHER", {"t": "x"})
    estore.m365_set_wants(uid, list(wants.values()))
    assert all(estore.m365_get_cursor(uid, r) for r in wants) and estore.m365_get_cursor(uid, "files:OTHER") is None


def _page(*files: str, next_token: str = "", delta_token: str = "") -> tuple[int, dict[str, Any]]:
    link = f"{GRAPH}/drives/D1/root/delta?token={next_token or delta_token}"
    return 200, {"value": [_file(f, f"{f}.txt") for f in files],
                 "@odata.nextLink" if next_token else "@odata.deltaLink": link}


def _ids(delivered: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [d[1]["payload"]["id"] for d in delivered]


async def test_file_backlog_is_spread_over_passes_without_dropping(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(m365_poller, "MAX_FILE_EVENTS_PER_PASS", 2)
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "file.changed", "drive_id": "D1"}])
    await poller.poll_all()
    graph.pages = {"T0": _page("a", "b", next_token="P1"), "P1": _page("c", "d", next_token="P2"),
                   "P2": _page("e", delta_token="T1")}
    started = estore.m365_get_cursor(uid, "files:D1")["at"]
    clock.now = T0 + dt.timedelta(minutes=5)
    await poller.poll_all()
    cur = estore.m365_get_cursor(uid, "files:D1")
    assert _ids(delivered) == ["a", "b"] and cur["link"].endswith("token=P1")
    assert cur["at"] == started  # still catching up: the window of "created" does not move
    for _ in range(2):
        clock.now += dt.timedelta(minutes=5)
        await poller.poll_all()
    assert _ids(delivered) == ["a", "b", "c", "d", "e"]
    cur = estore.m365_get_cursor(uid, "files:D1")
    assert cur["link"].endswith("token=T1") and cur["at"] == _z(clock.now)


async def test_file_feed_longer_than_ten_pages_advances(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "file.changed", "drive_id": "D1"}])
    await poller.poll_all()
    graph.pages = {f"P{n}" if n else "T0": _page(f"f{n}", next_token=f"P{n + 1}") for n in range(12)}
    graph.pages["P12"] = _page("last", delta_token="T1")
    clock.now = T0 + dt.timedelta(minutes=5)
    await poller.poll_all()
    assert len(delivered) == 13 and estore.m365_get_cursor(uid, "files:D1")["link"].endswith("token=T1")


@pytest.mark.parametrize("gone", [(410, {}), (404, {"error": {"code": "syncStateNotFound"}})])
async def test_expired_delta_link_recovers_from_the_last_pass(tmp_path: Path, gone) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "file.changed", "drive_id": "D1"}])
    await poller.poll_all()
    last = estore.m365_get_cursor(uid, "files:D1")["at"]
    graph.pages = {"T0": gone, last: _page("missed", delta_token="T5")}
    clock.now = T0 + dt.timedelta(days=30)
    await poller.poll_all()
    assert _ids(delivered) == ["missed"]
    assert estore.m365_get_cursor(uid, "files:D1")["link"].endswith("token=T5")


async def test_expired_delta_link_without_timestamp_support_restarts_from_now(tmp_path: Path, caplog) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "file.changed", "drive_id": "D1"}])
    await poller.poll_all()
    last = estore.m365_get_cursor(uid, "files:D1")["at"]
    graph.pages = {"T0": (410, {}), last: (400, {})}
    clock.now = T0 + dt.timedelta(days=30)
    await poller.poll_all()
    cur = estore.m365_get_cursor(uid, "files:D1")
    assert delivered == [] and graph.delta_calls == 2 and cur["at"] == _z(clock.now)
    assert "may have been missed" in caplog.text


async def test_one_failing_feed_does_not_stop_the_others(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    estore.m365_set_wants(uid, [{"event": "mail.received"},
                                {"event": "calendar.upcoming", "minutes_before": 10}])
    await poller.poll_all()
    graph.fail_mail = True
    graph.events = [_event("SOON", T0 + dt.timedelta(minutes=8))]
    await poller.poll_all()
    assert _ids(delivered) == ["SOON"]


async def test_shared_mailbox_has_its_own_feed(tmp_path: Path) -> None:
    app, graph, uid, poller, delivered, clock, _ = await _env(tmp_path)
    estore = app.state.platform.enterprise.estore
    async with client(app) as c:
        r = await c.put("/internal/m365/triggers", headers=_w(), json={"wants": [
            {"event": "mail.received", "mailbox": "x@y.com/.."}]})
        assert r.status_code == 422
        r = await c.put("/internal/m365/triggers", headers=_w(), json={"wants": [
            {"event": "mail.received", "mailbox": "Operacao@corp.com"}]})
        assert r.status_code == 200, r.text
    assert estore.m365_list_wants() == [(uid, [{"event": "mail.received", "mailbox": BOX}])]
    graph.urls.clear()
    await poller.poll_all()  # pack off: the shared mailbox is never touched
    assert not any(BOX in u for u in graph.urls) and estore.m365_get_cursor(uid, f"mail:{BOX}") is None
    estore._exec("UPDATE m365_tokens SET scopes = scopes || ' Mail.Read.Shared'")
    cfg = app.state.platform.enterprise.m365_config()
    object.__setattr__(app.state.platform.enterprise, "m365_config", lambda: dataclasses.replace(cfg, packs=("shared_mail",)))
    graph.mail = [_mail("OLD1", T0 - dt.timedelta(hours=3))]
    await poller.poll_all()  # first pass records "now"
    assert delivered == [] and estore.m365_get_cursor(uid, f"mail:{BOX}") is not None
    assert estore.m365_get_cursor(uid, "mail") is None
    clock.t = T0 + dt.timedelta(minutes=10)
    graph.mail.append(_mail("NEW1", T0 + dt.timedelta(minutes=5)))
    await poller.poll_all()
    assert [d[1]["payload"]["mailbox"] for d in delivered] == [BOX]
    assert any(u.startswith(f"/users/{BOX}/mailFolders/inbox/messages") for u in graph.urls)
