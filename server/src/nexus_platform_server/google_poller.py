# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.
"""Google event poller for workflow triggers (``mail.received``, ``mail.sent``,
``calendar.upcoming``, ``file.changed``).

Same rules as ``m365_poller``: outbound calls only; only users whose enabled workflows
declared a need (table ``google_wants``) and who are active, allowed and connected; the
first pass records "now"; events carry metadata only (untrusted text); delivery is
at-least-once and a cursor only moves past events the worker accepted (it dedupes on the
idempotency key). What is specific to Google:

* Polling is per connected account; a trigger may name one (``account``).
* Mail uses ONE history feed for received and sent mail. Google keeps history for a week
  at best and sometimes only hours: when it is gone, mail since the last pass is listed
  by date instead, so nothing is lost or replayed.
* The calendar sync token cannot be combined with a time window, so upcoming events are
  read with a plain window query plus a seen-set.
* Drive's change feed also reports stars, sharing and moves. They do not touch
  ``modifiedTime``, so a change to a file not modified recently is not an event. Drive has
  no paths either: the folder is resolved by walking up the parents.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from collections.abc import Callable
from typing import Any

import httpx

from .backup.boot import schedulers_paused
from .events.turns import Turn, always
from .capabilities import flag_allowed
from .google import GoogleError
from .google_client import GoogleClient, GoogleOpError
from .google_ops import _headers, _id, _meta, _millis, _people, _person
from .google_ops_files import FOLDER
from .m365_poller import CAL_SEEN_KEEP, FILE_CREATED_LOOKBACK, Deliver, _iso, _key, _utc

log = logging.getLogger(__name__)

MAX_MAIL_PER_PASS = 25
MAX_TEXT = 300  # subjects, names and places are written by outsiders; the worker caps the whole event
_FREE_TEXT = ("subject", "from_name", "from_address", "location", "organizer", "name", "modified_by")
MAX_MAIL_LOOKED_AT = 200  # drafts, archived and spam messages cost a call but are not events
MAX_FILES_PER_PASS = 200
RECOVERY_LOOKBACK = dt.timedelta(minutes=2)
FILE_MODIFIED_LOOKBACK = dt.timedelta(hours=24)
_MAIL_EVENTS = {"mail.received": "INBOX", "mail.sent": "SENT"}
_CHANGE_FIELDS = (
    "nextPageToken,newStartPageToken,changes(changeType,removed,fileId,time,file(id,name,mimeType,size,"
    "createdTime,modifiedTime,trashed,parents,webViewLink,ownedByMe,lastModifyingUser(displayName,me),"
    "trashingUser(displayName,me)))")


class _Refused(Exception):
    """The worker did not accept an event: stop here, the next pass retries from the cursor."""


class GooglePoller:
    def __init__(
        self, ent: Any, deliver: Deliver, *, clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self._ent = ent
        self._deliver = deliver
        self._clock = clock

    async def run_forever(self, turn: Turn = always) -> None:
        while True:
            await asyncio.sleep(self._ent.google_config().poll_interval_s)
            try:
                with turn() as mine:  # one poller per home: see events/turns.py
                    if mine:
                        await self.poll_all()
            except Exception:  # noqa: BLE001 — the loop must outlive any one bad pass
                log.exception("google poll pass failed")

    async def poll_all(self) -> None:
        app_config = getattr(self._ent, "config", None)
        if app_config is not None and schedulers_paused(app_config.data_dir):
            return  # restore drill: never act on real mailboxes
        if not self._ent.google_config().ready:
            return
        wants = self._ent.estore.google_list_wants()
        if not wants:
            return
        async with self._ent.http_factory() as http:
            for user_id, want in wants:
                if not self._eligible(user_id):
                    continue
                for row in self._ent.estore.google_accounts(user_id):
                    if row["state"] == "ok":
                        await self._poll_account(http, user_id, row, want)

    def _eligible(self, user_id: str) -> bool:
        user = self._ent.store.get_user(user_id)
        if not user or user.get("status") != "active":
            return False
        if user.get("role") == "master":
            return True
        plan = self._ent.store.get_plan(str(user.get("plan_id") or ""))
        return flag_allowed(plan, "can_google") and flag_allowed(plan, "can_workflows")

    async def _poll_account(
        self, http: httpx.AsyncClient, user_id: str, row: dict[str, Any], wants: list[dict[str, Any]]
    ) -> None:
        email = str(row["email"]).casefold()
        mine = [w for w in wants if str(w.get("account") or email).casefold() == email]
        p = _Account(self, self._ent.google.client(http, user_id, row), user_id, row)
        jobs: list[Any] = []
        mail = {str(w["event"]) for w in mine if w.get("event") in _MAIL_EVENTS}
        if mail:
            jobs.append(lambda: p.mail(mail))
        minutes = sorted({int(w["minutes_before"]) for w in mine if w.get("event") == "calendar.upcoming"})
        if minutes:
            jobs.append(lambda: p.calendar(minutes))
        for drive in sorted({str(w["drive_id"]) for w in mine if w.get("event") == "file.changed"}):
            jobs.append(lambda drive=drive: p.files(drive))
        for job in jobs:  # one resource failing (scope not granted, throttled) never stops the others
            try:
                await job()
            except _Refused:
                pass
            except (GoogleError, GoogleOpError) as exc:
                log.info("google poll skipped for user %s: %s", user_id, getattr(exc, "code", "") or exc)
            except Exception:  # noqa: BLE001
                log.warning("google poll failed for user %s", user_id, exc_info=True)


class _Account:
    """One pass over one connected account."""

    def __init__(self, poller: GooglePoller, g: GoogleClient, user_id: str, row: dict[str, Any]) -> None:
        self._g = g
        self._store = poller._ent.estore
        self._deliver = poller._deliver
        self._now = poller._clock()
        self._uid = user_id
        self._sub = str(row["sub"])

    def _cursor(self, resource: str) -> dict[str, Any] | None:
        return self._store.google_get_cursor(self._uid, self._sub, resource)

    def _save(self, resource: str, cursor: dict[str, Any]) -> None:
        self._store.google_put_cursor(self._uid, self._sub, resource, cursor)

    async def _send(self, event: str, payload: dict[str, Any], *key: Any) -> None:
        payload = {k: v[:MAX_TEXT] if k in _FREE_TEXT else v for k, v in payload.items()}
        status = await self._deliver(self._uid, {
            "event": event, "idempotency_key": _key(event, self._sub, *key),
            "payload": {"account": self._g.email, **payload},
        })
        if status in (413, 422):  # it will never be accepted: retrying would block everything after it
            log.warning("google event %s dropped: the worker answered %s", event, status)
            return
        if status not in (200, 202):
            raise _Refused

    # mail ----------------------------------------------------------------------------
    async def mail(self, wanted: set[str]) -> None:
        cur = self._cursor("mail")
        if cur is None:
            self._save("mail", {"h": await self._history_id(), "t": _iso(self._now)})
            return
        if cur.get("h"):
            try:
                await self._mail_history(cur, wanted)
                return
            except GoogleOpError as exc:
                if exc.status != 404:
                    raise
            since = (_utc(str(cur.get("t"))) or self._now) - RECOVERY_LOOKBACK
            cur = {"h": "", "t": _iso(since)}
            self._save("mail", cur)
        await self._mail_recover(cur, wanted)

    async def _history_id(self) -> str:
        return str((await self._g.get("gmail", "/profile")).get("historyId") or "")

    async def _mail_history(self, cur: dict[str, Any], wanted: set[str]) -> None:
        page, sent, looked, done = None, 0, 0, str(cur["h"])
        seen: set[str] = set()
        while True:
            data = await self._g.get("gmail", "/history", startHistoryId=cur["h"], pageToken=page,
                                     historyTypes="messageAdded", maxResults=100)
            for record in data.get("history") or []:
                for added in record.get("messagesAdded") or []:
                    m = added.get("message") or {}
                    if not m.get("id") or m["id"] in seen:
                        continue
                    seen.add(m["id"])
                    if sent >= MAX_MAIL_PER_PASS or looked >= MAX_MAIL_LOOKED_AT:
                        return  # the rest comes with the next pass (the cursor stays behind it)
                    looked += 1
                    sent += await self._mail_event(str(m["id"]), m.get("labelIds"), wanted)
                done = str(record.get("id") or done)
                self._save("mail", {"h": done, "t": cur["t"]})
            page = data.get("nextPageToken")
            if not page:
                self._save("mail", {"h": str(data.get("historyId") or done), "t": _iso(self._now)})
                return

    async def _mail_recover(self, cur: dict[str, Any], wanted: set[str]) -> None:
        """History is gone: list by date, oldest first, then go back to the history feed."""
        fresh = await self._history_id()  # taken BEFORE listing, so nothing falls in between
        since = _utc(str(cur.get("t"))) or self._now
        ids: list[str] = []
        page = None
        for _ in range(10):
            data = await self._g.get("gmail", "/messages", q=f"after:{int(since.timestamp())}",
                                     maxResults=500, pageToken=page)
            ids += [str(m["id"]) for m in data.get("messages") or []]
            page = data.get("nextPageToken")
            if not page:
                break
        sent = 0
        for n, mid in enumerate(reversed(ids)):  # Gmail lists newest first
            if sent >= MAX_MAIL_PER_PASS or n >= MAX_MAIL_LOOKED_AT:
                return
            at: list[str] = []
            sent += await self._mail_event(mid, None, wanted, at)
            if at and at[0]:
                self._save("mail", {"h": "", "t": at[0]})
        self._save("mail", {"h": fresh, "t": _iso(self._now)})

    async def _mail_event(
        self, mid: str, labels: list[str] | None, wanted: set[str], at: list[str] | None = None
    ) -> int:
        """Sends the event(s) of one message; returns how many. A note to self is both
        received and sent."""
        if labels is not None and not any(_MAIL_EVENTS[e] in labels for e in wanted):
            return 0  # e.g. a draft being typed: no need to fetch it
        try:
            m = await _meta(self._g, mid, "Subject", "From", "To")
        except GoogleOpError as exc:
            if exc.status == 404:
                return 0  # deleted meanwhile
            raise
        labels = labels if labels is not None else m.get("labelIds") or []
        h, when, n = _headers(m), _millis(m), 0
        if at is not None:
            at.append(when)
        base = {
            "id": mid, "subject": h.get("subject", ""), "conversation_id": str(m.get("threadId") or ""),
            "has_attachments": (m.get("payload") or {}).get("mimeType") == "multipart/mixed",
        }
        for event in sorted(wanted):
            if _MAIL_EVENTS[event] not in labels:
                continue
            if event == "mail.received":
                sender = _person(h.get("from", ""))
                extra = {
                    "from_name": sender["name"], "from_address": sender["email"], "received_at": when,
                    "is_read": "UNREAD" not in (m.get("labelIds") or []),
                    "importance": "high" if "IMPORTANT" in (m.get("labelIds") or []) else "normal",
                }
            else:
                to = [p["email"][:MAX_TEXT] for p in _people(h.get("to", ""))]
                extra = {"to": to[:10], "to_count": len(to), "sent_at": when}
            await self._send(event, {**base, **extra}, mid)
            n += 1
        return n

    # calendar --------------------------------------------------------------------------
    async def calendar(self, minutes: list[int]) -> None:
        now = self._now
        seen: dict[str, str] = dict((self._cursor("calendar") or {}).get("seen") or {})
        data = await self._g.get(
            "calendar", "/calendars/primary/events", timeMin=_iso(now),
            timeMax=_iso(now + dt.timedelta(minutes=max(minutes))), singleEvents="true", orderBy="startTime",
            timeZone="UTC", maxResults=100)
        try:
            for e in data.get("items") or []:
                raw = str((e.get("start") or {}).get("dateTime") or "")  # all-day events have only a date
                if not e.get("id") or not raw or e.get("status") == "cancelled":
                    continue
                start = _aware(raw)
                left = (start - now).total_seconds() if start else 0
                for mb in minutes:
                    key = _key("cal", self._sub, e["id"], _iso(start) if start else "", mb)
                    if not 0 < left <= mb * 60 or key in seen:
                        continue
                    org = e.get("organizer") or {}
                    await self._send("calendar.upcoming", {
                        "id": str(e["id"]), "subject": str(e.get("summary") or ""), "start": _iso(start),
                        "end": _iso(_aware(str((e.get("end") or {}).get("dateTime") or "")) or start),
                        "location": str(e.get("location") or ""),
                        "organizer": str(org.get("email") or org.get("displayName") or ""),
                        "is_online": bool(e.get("hangoutLink") or e.get("conferenceData")), "minutes_before": mb,
                    }, e["id"], _iso(start), mb)
                    seen[key] = _iso(start)
        finally:
            horizon = now - CAL_SEEN_KEEP
            self._save("calendar", {"seen": {k: v for k, v in seen.items() if (_utc(v) or now) >= horizon}})

    # files -------------------------------------------------------------------------------
    async def files(self, drive: str) -> None:
        resource, cur, now = f"files:{drive}", self._cursor(f"files:{drive}"), self._now
        scope = ({"restrictToMyDrive": "true"} if drive == "me" else
                 {"driveId": drive, "includeItemsFromAllDrives": "true"}) | {"supportsAllDrives": "true"}
        if cur is None:
            where = {} if drive == "me" else {"driveId": drive}
            start = await self._g.get("drive", "/changes/startPageToken", supportsAllDrives="true", **where)
            self._save(resource, {"token": str(start["startPageToken"]), "at": _iso(now), "since": _iso(now)})
            return
        changes: list[dict[str, Any]] = []
        token, backlog = str(cur["token"]), False
        while len(changes) < MAX_FILES_PER_PASS:
            data = await self._g.get("drive", "/changes", pageToken=token, pageSize=100, fields=_CHANGE_FIELDS, **scope)
            changes += data.get("changes") or []
            token = str(data.get("nextPageToken") or data.get("newStartPageToken") or token)
            backlog = bool(data.get("nextPageToken"))
            if not backlog:
                break
        since, prev = (_utc(str(cur.get(k) or "")) or now for k in ("since", "at"))
        new_from = max(since, prev - FILE_CREATED_LOOKBACK)
        created: dict[str, str] = dict(cur.get("created") or {})  # ids already reported as created
        folders: dict[str, str | None] = {}
        for c in changes:
            f, fid = c.get("file") or {}, str(c.get("fileId") or "")
            if not fid or c.get("changeType") == "drive" or f.get("mimeType") == FOLDER:
                continue
            gone = bool(c.get("removed") or f.get("trashed"))
            born, modified = _utc(str(f.get("createdTime") or "")), str(f.get("modifiedTime") or c.get("time") or "")
            if gone:
                kind = "deleted"
            elif born and born >= new_from and fid not in created:
                kind, created[fid] = "created", _iso(born)
            elif (_utc(modified) or now) < prev - FILE_MODIFIED_LOOKBACK:
                continue  # starred, shared or moved: the file itself did not change
            else:
                kind = "modified"
            who = (f.get("trashingUser") if gone else None) or f.get("lastModifyingUser") or {}
            payload = {
                "id": fid, "drive_id": drive, "name": str(f.get("name") or ""), "kind": kind,
                "change": "deleted" if gone else "changed", "modified_at": modified,
                "modified_by": str(who.get("displayName") or ""),
                # only the owner can put a My Drive file in the trash
                "by_me": bool(who.get("me")) or (gone and "trashingUser" not in f and bool(f.get("ownedByMe"))),
                "size": int(f.get("size") or 0), "link": str(f.get("webViewLink") or ""),
            }
            folder = await self._folder((f.get("parents") or [""])[0], drive, folders)
            if folder is not None:  # "" = the root; absent = unknown
                payload["folder"] = folder
            await self._send("file.changed", payload, drive, fid, modified, payload["change"])
        # While catching up, "at" stays at the last complete pass: the "did the file really
        # change" test below compares with it.
        if not backlog:
            created = {k: v for k, v in created.items() if (_utc(v) or now) >= now - FILE_CREATED_LOOKBACK}
        self._save(resource, {"token": token, "at": _iso(prev if backlog else now), "since": _iso(since),
                              "created": created})

    async def _folder(self, fid: str, drive: str, cache: dict[str, str | None], depth: int = 0) -> str | None:
        if fid == drive:
            return ""  # the root of a shared drive has the drive's own id
        if not fid or depth > 20:
            return None
        if fid not in cache:
            cache[fid] = None  # also ends a parent loop
            try:
                f = await self._g.get("drive", f"/files/{_id(fid, 'folder')}", fields="id,name,parents",
                                      supportsAllDrives="true")
            except GoogleOpError as exc:
                if exc.status not in (403, 404):
                    raise
                return None
            if not f.get("parents"):
                cache[fid] = "" if drive == "me" else None
            else:
                above = await self._folder(str(f["parents"][0]), drive, cache, depth + 1)
                cache[fid] = None if above is None else "/".join(x for x in (above, str(f.get("name") or "")) if x)
        return cache[fid]


def _aware(value: str) -> dt.datetime | None:
    try:
        at = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return at.astimezone(dt.UTC) if at.tzinfo else at.replace(tzinfo=dt.UTC)
