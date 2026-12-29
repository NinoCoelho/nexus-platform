# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.
"""Google poller for workflow triggers: declaration, mail history (and its expiry), calendar
window, Drive changes, delivery failures, eligibility and the folder picker. Fake Google."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from enterprise_fakes import client, install_transport, make_user
from google_fakes import ANA, WORK, connect, mail, setup_google, uid_of
from nexus_platform_server import google_poller
from nexus_platform_server.google_poller import GooglePoller

T0 = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.UTC)
MAIL, SENT = {"event": "mail.received"}, {"event": "mail.sent"}
FILES = {"event": "file.changed", "account": ANA["email"], "drive_id": "me"}


def z(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Feed:
    """Gmail history, calendar and Drive changes with Google's paging and expiry behaviour."""

    def __init__(self) -> None:
        self.mail: dict[str, dict] = {}
        self.history: list[tuple[int, str]] = []  # (history id, message id)
        self.hid = 100
        self.oldest = 0  # history before this answers 404
        self.events: list[dict] = []
        self.changes: list[dict] = []
        self.folders = {"ROOT": {"id": "ROOT", "name": "My Drive"},
                        "A": {"id": "A", "name": "Contratos", "parents": ["ROOT"]},
                        "B": {"id": "B", "name": "2026", "parents": ["A"]}}
        self.seen: list[tuple[str, str, dict]] = []

    def add_mail(self, mid: str, at: dt.datetime, **kw) -> None:
        self.hid += 1
        self.mail[mid] = mail(mid, at=int(at.timestamp() * 1000), **kw)
        self.history.append((self.hid, mid))

    def add_file(self, fid: str, at: dt.datetime, *, born: dt.datetime | None = None, **kw) -> None:
        self.changes.append({"changeType": "file", "fileId": fid, "time": z(at), "file": {
            "id": fid, "name": f"{fid}.pdf", "mimeType": "application/pdf", "size": "7", "parents": ["B"],
            "createdTime": z(born or at), "modifiedTime": z(at),
            "lastModifyingUser": {"displayName": "Bob", "me": False}, **kw}})

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        url = request.url
        if url.host not in ("gmail.googleapis.com", "www.googleapis.com"):
            return None
        q, path = dict(url.params), url.path
        self.seen.append((request.headers["authorization"].split("|")[1], path, q))
        ok = lambda body: httpx.Response(200, json=body)  # noqa: E731
        if path.endswith("/profile"):
            return ok({"historyId": str(self.hid)})
        if path.endswith("/history"):
            start = int(q["startHistoryId"])
            if start < self.oldest:
                return httpx.Response(404, json={"error": {"code": 404}})
            rows = [r for r in self.history if r[0] > start]
            at = int(q.get("pageToken") or 0)
            out = {"historyId": str(self.hid), "history": [
                {"id": str(h), "messagesAdded": [{"message": {"id": m, "labelIds": self.mail[m]["labelIds"]}}]}
                for h, m in rows[at:at + 2]]}
            return ok(out | ({"nextPageToken": str(at + 2)} if len(rows) > at + 2 else {}))
        if path.endswith("/messages"):
            after = int(re.search(r"after:(\d+)", q["q"]).group(1)) * 1000
            rows = sorted(self.mail.values(), key=lambda m: -int(m["internalDate"]))
            return ok({"messages": [{"id": m["id"]} for m in rows if int(m["internalDate"]) >= after]})
        if "/messages/" in path:
            m = self.mail.get(path.rsplit("/", 1)[1])
            return ok(m) if m else httpx.Response(404, json={})
        if path.endswith("/calendars/primary/events"):
            return ok({"items": [e for e in self.events
                                 if q["timeMin"] <= e["start"].get("dateTime", "9") <= q["timeMax"]]})
        if path.endswith("/changes/startPageToken"):
            return ok({"startPageToken": str(len(self.changes))})
        if path.endswith("/changes"):
            at = int(q["pageToken"])
            more = len(self.changes) > at + 2
            return ok({"changes": self.changes[at:at + 2],
                       **({"nextPageToken": str(at + 2)} if more else {"newStartPageToken": str(len(self.changes))})})
        if path.endswith("/drives"):
            return ok({"drives": [{"id": "SD1", "name": "Equipe"}]})
        if path.endswith("/files"):
            return ok({"files": [self.folders["A"]]})
        f = self.folders.get(path.rsplit("/", 1)[1])
        return ok(f) if f else httpx.Response(404, json={})


async def env(tmp_path: Path, *people: dict, wants: list[dict], **cfg):
    app, fake, master = await setup_google(tmp_path, **cfg)
    feed = Feed()
    install_transport(app, fake.handle, feed.handle)
    for who in people or (ANA,):
        await connect(app, fake, master, who)
    uid = uid_of(app, "root@corp.com")
    ent = app.state.platform.enterprise
    ent.estore.google_set_wants(uid, wants)
    x = SimpleNamespace(app=app, fake=fake, master=master, feed=feed, uid=uid, ent=ent, now=T0, status=202, out=[])

    async def deliver(user_id: str, body: dict) -> int:
        x.out.append((user_id, body))
        return x.status

    poller = GooglePoller(ent, deliver, clock=lambda: x.now)

    async def step(minutes: int = 5) -> list[dict]:
        x.now += dt.timedelta(minutes=minutes)
        x.out.clear()
        await poller.poll_all()
        return [b for _u, b in x.out]

    x.step, x.poller = step, poller
    return x


def ids(events: list[dict]) -> list[tuple[str, str]]:
    return [(e["event"], e["payload"]["id"]) for e in events]


async def test_mail_first_pass_records_now_then_received_and_sent_once(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[MAIL, SENT])
    x.feed.add_mail("old", T0)
    assert await x.step() == []  # never replays old mail
    x.feed.add_mail("in", x.now, labels=("INBOX", "UNREAD", "IMPORTANT"), sender="Ana B <ana@corp.com>")
    x.feed.add_mail("draft", x.now, labels=("DRAFT",))
    x.feed.add_mail("out", x.now, labels=("SENT",), to="C <c@x.com>, d@x.com")
    x.feed.add_mail("self", x.now, labels=("SENT", "INBOX"))
    got = await x.step()
    assert ids(got) == [("mail.received", "in"), ("mail.sent", "out"), ("mail.received", "self"), ("mail.sent", "self")]
    p = got[0]["payload"]
    assert (p["account"], p["from_address"], p["importance"], p["is_read"]) == (ANA["email"], "ana@corp.com", "high", False)
    assert got[1]["payload"]["to"] == ["c@x.com", "d@x.com"] and got[1]["payload"]["to_count"] == 2
    assert "corpo" not in str(got)  # metadata only, never the body
    assert not any(path.endswith("/messages/draft") for _a, path, _q in x.feed.seen)
    assert await x.step() == []


async def test_mail_refused_by_the_worker_is_retried_with_the_same_key(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[MAIL])
    await x.step()
    for i in range(3):
        x.feed.add_mail(f"m{i}", x.now)
    x.status = 503
    first = await x.step()
    assert ids(first) == [("mail.received", "m0")]  # stops at the first refusal
    x.status = 202
    again = await x.step()
    assert ids(again) == [("mail.received", f"m{i}") for i in range(3)]
    assert again[0]["idempotency_key"] == first[0]["idempotency_key"]


async def test_expired_history_neither_loses_nor_replays_mail(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[MAIL])
    x.feed.add_mail("before", T0 - dt.timedelta(hours=1))
    await x.step()
    for i in range(3):
        x.feed.add_mail(f"m{i}", x.now + dt.timedelta(minutes=i + 1))
    x.feed.oldest = x.feed.hid
    x.status = 503
    assert ids(await x.step()) == [("mail.received", "m0")]
    x.status = 202
    assert ids(await x.step()) == [("mail.received", f"m{i}") for i in range(3)]  # oldest first
    assert await x.step() == []
    x.feed.add_mail("next", x.now)  # and the history feed is back in use
    x.feed.seen.clear()
    assert ids(await x.step()) == [("mail.received", "next")]
    assert not any(p.endswith("/messages") for _a, p, _q in x.feed.seen)


async def test_a_burst_of_mail_is_spread_over_passes(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[MAIL])
    await x.step()
    for i in range(30):
        x.feed.add_mail(f"m{i}", x.now)
    a, b = await x.step(), await x.step()
    assert len(a) == 25 and [i for _e, i in ids(a + b)] == [f"m{i}" for i in range(30)]


async def test_calendar_fires_once_inside_the_window(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[{"event": "calendar.upcoming", "minutes_before": 10}])
    start = T0 + dt.timedelta(minutes=20)
    x.feed.events = [
        {"id": "E1", "summary": "Daily", "start": {"dateTime": z(start)}, "end": {"dateTime": z(start)},
         "hangoutLink": "https://meet", "organizer": {"email": "bob@x.com"}},
        {"id": "ALLDAY", "start": {"date": "2026-01-01"}},
    ]
    assert await x.step(5) == []  # 15 minutes left
    x.status = 500
    assert ids(await x.step(6)) == [("calendar.upcoming", "E1")]
    x.status = 202
    got = await x.step(1)
    assert ids(got) == [("calendar.upcoming", "E1")] and got[0]["payload"]["is_online"] is True
    assert got[0]["payload"]["start"] == z(start) and got[0]["payload"]["minutes_before"] == 10
    assert await x.step(1) == []
    _a, _p, q = next(s for s in x.feed.seen if s[1].endswith("/events"))
    assert "syncToken" not in q and q["singleEvents"] == "true"


async def test_file_changes_kind_folder_and_own_changes(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[FILES])
    x.feed.add_file("old", T0)
    assert await x.step() == []
    long_ago = T0 - dt.timedelta(days=90)
    x.feed.add_file("new", x.now)
    x.feed.add_file("edit", x.now, born=long_ago, lastModifyingUser={"displayName": "Me", "me": True})
    x.feed.add_file("star", long_ago, born=long_ago)  # shared/starred: modifiedTime did not move
    x.feed.add_file("bin", x.now, born=long_ago, trashed=True, ownedByMe=True)
    x.feed.changes.append({"changeType": "file", "fileId": "gone", "removed": True, "time": z(x.now)})
    x.feed.add_file("dir", x.now, mimeType="application/vnd.google-apps.folder")
    x.status = 503
    assert len(await x.step()) == 1
    x.status = 202
    got = {e["payload"]["id"]: e["payload"] for e in await x.step()}
    assert {k: v["kind"] for k, v in got.items()} == {
        "new": "created", "edit": "modified", "bin": "deleted", "gone": "deleted"}
    assert got["new"]["folder"] == "Contratos/2026" and got["new"]["drive_id"] == "me"
    assert "folder" not in got["gone"]  # unknown, so a folder filter never matches it
    assert [got[k]["by_me"] for k in ("new", "edit", "bin")] == [False, True, True]
    x.feed.add_file("new", x.now, born=x.now - dt.timedelta(minutes=5))
    assert [e["payload"]["kind"] for e in await x.step()] == ["modified"]  # created only once
    assert await x.step() == []


async def test_shared_drive_is_polled_as_the_named_account_only(tmp_path: Path) -> None:
    x = await env(tmp_path, ANA, WORK, wants=[{**FILES, "account": WORK["email"].upper(), "drive_id": "SD1"}])
    await x.step()
    x.feed.folders["A"]["parents"] = ["SD1"]
    x.feed.add_file("f", x.now)
    x.feed.seen.clear()
    got = await x.step()
    assert got[0]["payload"]["folder"] == "Contratos/2026" and got[0]["payload"]["account"] == WORK["email"]
    assert {a for a, _p, _q in x.feed.seen} == {WORK["email"]}
    q = next(q for _a, p, q in x.feed.seen if p.endswith("/changes"))
    assert q["driveId"] == "SD1" and q["includeItemsFromAllDrives"] == "true"


async def test_any_account_polls_all_and_one_broken_account_does_not_stop_the_other(tmp_path: Path) -> None:
    x = await env(tmp_path, ANA, WORK, wants=[MAIL])
    await x.step()
    x.feed.add_mail("m", x.now)
    got = await x.step()
    assert sorted(e["payload"]["account"] for e in got) == sorted([ANA["email"], WORK["email"]])
    assert len({e["idempotency_key"] for e in got}) == 2  # the same id in two mailboxes is two events
    x.ent.estore._exec("UPDATE google_accounts SET state='reconnect' WHERE sub=?", (ANA["sub"],))
    x.feed.add_mail("n", x.now)
    assert [e["payload"]["account"] for e in await x.step()] == [WORK["email"]]


async def test_only_active_allowed_connected_users_are_polled(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[])
    token = await make_user(x.app, x.master, "u@corp.com")
    uid = uid_of(x.app, "u@corp.com")
    store = x.app.state.platform.store
    store.create_plan("only-g", "G", None, 25, 0, 20, "pool", '{"can_google": true, "can_workflows": false}')

    def plan(pid: str) -> None:
        x.ent.estore._exec("UPDATE users SET plan_id=? WHERE id=?", (pid, uid))

    plan("google")
    await connect(x.app, x.fake, token, ANA)
    x.ent.estore.google_set_wants(uid, [MAIL])
    await x.step()
    assert x.feed.seen
    plan("only-g")
    x.feed.seen.clear()
    await x.step()
    assert x.feed.seen == []
    plan("google")
    await x.step()
    assert x.feed.seen
    x.ent.estore.set_user_status(uid, "disabled")
    assert x.ent.estore.google_list_wants() == [] and x.ent.estore.google_accounts(uid) == []
    x.feed.seen.clear()
    await x.step()
    assert x.feed.seen == []


async def test_withdrawn_wants_and_disconnect_forget_cursors(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[MAIL])
    await x.step()
    get = lambda: x.ent.estore.google_get_cursor(x.uid, ANA["sub"], "mail")  # noqa: E731
    assert get()
    x.ent.estore.google_set_wants(x.uid, [])
    assert get() is None and x.ent.estore.google_list_wants() == []
    x.ent.estore.google_put_cursor(x.uid, "unknown-sub", "mail", {"h": "1"})
    assert x.ent.estore.google_get_cursor(x.uid, "unknown-sub", "mail") is None  # no row without an account
    x.ent.estore.google_set_wants(x.uid, [MAIL])
    await x.step()
    async with client(x.app, x.master) as c:
        assert (await c.delete(f"/google/accounts/{ANA['sub']}")).status_code in (200, 204)
    assert get() is None and x.ent.estore.google_list_wants()  # the declaration stays


@pytest.mark.parametrize("want", [
    {"event": "teams.message"}, {"event": "mail.received", "account": 5}, {"event": "file.changed", "drive_id": "me"},
    {"event": "file.changed", "drive_id": "../x", "account": "a@x.com"}, {"event": "calendar.upcoming", "minutes_before": 0},
    "x",
])
async def test_declaration_validates(tmp_path: Path, want) -> None:
    x = await env(tmp_path, wants=[])
    x.app.state.platform.supervisor.get_by_token = lambda _t: SimpleNamespace(user_id=x.uid)
    async with client(x.app, "inst") as c:
        url = "/internal/google/triggers"
        assert (await c.put(url, json={"wants": [want]})).status_code == 422
        r = await c.put(url, json={"wants": [{**MAIL, "junk": 1}, {**FILES, "folder": "x"}]})
    assert r.status_code == 200 and x.ent.estore.google_list_wants() == [(x.uid, [MAIL, FILES])]


async def test_declaration_needs_an_instance_token(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[])
    async with client(x.app, x.master) as c:
        assert (await c.put("/internal/google/triggers", json={"wants": []})).status_code in (401, 403)


async def test_picker_lists_drives_and_folders_of_the_users_own_account(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[])
    async with client(x.app, x.master) as c:
        r = await c.get("/google/browse/drives", params={"account": ANA["email"]})
        assert r.json()["shared_drives"][0]["name"] == "Equipe"
        r = await c.get("/google/browse/folders", params={"account": ANA["email"], "folder_id": "ROOT"})
        assert r.json() == {"folders": [{"id": "A", "name": "Contratos"}], "truncated": False}
        assert (await c.get("/google/browse/drives", params={"account": "other@x.com"})).status_code >= 400
        assert (await c.get("/google/browse/files", params={"account": ANA["email"]})).status_code == 422


async def test_an_oversized_or_unacceptable_mail_never_blocks_the_next_ones(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[MAIL])
    await x.step()
    x.feed.add_mail("huge", x.now, subject="é" * 5000)
    x.feed.add_mail("next", x.now)
    x.status = 413
    got = await x.step()
    assert ids(got) == [("mail.received", "huge"), ("mail.received", "next")]
    assert len(got[0]["payload"]["subject"]) == 300
    assert await x.step() == []


async def test_turning_one_workflow_off_and_on_does_not_replay(tmp_path: Path) -> None:
    x = await env(tmp_path, wants=[MAIL, FILES])
    await x.step()
    x.ent.estore.google_set_wants(x.uid, [FILES])
    x.feed.add_mail("while-off", x.now)
    x.feed.add_file("f", x.now)
    assert ids(await x.step()) == [("file.changed", "f")]  # the other feed is untouched
    x.ent.estore.google_set_wants(x.uid, [MAIL, FILES])
    assert await x.step() == []
    x.feed.add_mail("after", x.now)
    assert ids(await x.step()) == [("mail.received", "after")]


async def test_a_long_file_backlog_keeps_old_modifications(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(google_poller, "MAX_FILES_PER_PASS", 2)
    x = await env(tmp_path, wants=[FILES])
    assert await x.step() == []
    born = T0 - dt.timedelta(days=90)
    for n in range(5):  # changed while the server was down
        x.feed.add_file(f"f{n}", T0 + dt.timedelta(hours=1), born=born)
    got = []
    for minutes in (3 * 24 * 60, 5, 5):
        got += [e["payload"]["id"] for e in await x.step(minutes)]
    assert got == ["f0", "f1", "f2", "f3", "f4"]
