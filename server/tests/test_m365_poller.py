# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 poller for workflow triggers: declaration route, mail/calendar events,
cursors, delivery failures and eligibility. Fake IdP/Graph via MockTransport."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote, urlparse

import httpx

from enterprise_fakes import GRAPH, client, install_transport, make_user
from nexus_platform_server.m365_poller import M365Poller
from test_m365 import _connect, _setup

T0 = dt.datetime(2026, 1, 1, 12, 0, 0, tzinfo=dt.UTC)


def _z(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeGraph:
    def __init__(self) -> None:
        self.mail: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.seen: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = str(request.url)
        if not url.startswith(GRAPH):
            return None
        self.seen.append(unquote(url))
        path = urlparse(url).path
        if path.endswith("/me/mailFolders/inbox/messages"):
            return httpx.Response(200, json={"value": sorted(self.mail, key=lambda m: m["receivedDateTime"])})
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
