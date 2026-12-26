# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 event poller for workflow triggers (``mail.received``, ``mail.sent``,
``calendar.upcoming``, ``teams.message``, ``file.changed``).

The gateway is the only place that holds Graph tokens, so it polls on behalf of each
user whose workflows declared a need (``PUT /internal/m365/triggers``, table
``m365_wants``) and pushes plain events to that user's worker (``/workflows/events/m365``).

Rules:
* Outbound calls only (no public endpoint, nothing to renew). One pass every
  ``[m365] poll_interval_s`` (default 300 s); a missed pass is recovered by the next.
* Only users with a declaration are polled, and only when the connector is on, the
  account is active, the group has ``can_m365`` + ``can_workflows`` and a token exists.
  The first pass of a user only records "now": old mail never replays as events.
* Events carry Graph *metadata* only (never bodies or previews). Every text field is
  untrusted data; the worker exposes it to stages as ``${trigger.event.*}`` references.
* Delivery is at-least-once: a cursor/seen-set only advances for events the worker
  accepted, and the worker dedupes on the idempotency key.
* ``teams.message`` polls only the chats/channels a workflow declared (and only while the admin
  pack ``teams`` is on); messages written by the user themself carry ``from_me`` and
  ``file.changed`` changes made by the user carry ``by_me`` so a workflow cannot loop on its
  own agent's actions unless it opts in with ``include_own``.
* Each thing watched (mailbox, chat, library...) is polled on its own: one failing never stops the
  others. The outcome goes to ``m365_health``, which the UI shows next to the trigger.
* ``file.changed`` uses the drive delta feed (first pass = "start from now"); the stored link moves
  page by page, once every event of the page was accepted, so a big backlog spreads over several
  passes. An expired link (410) restarts from "now" and is recorded as a gap. The feed says neither *how* a file changed
  nor its folder path: ``kind`` (created/modified/deleted) is derived from ``createdDateTime`` and
  ``folder`` is resolved from the parent id (one lookup per distinct folder in the pass).
* ``calendar.upcoming`` fires at the first pass where ``start - now <= minutes_before``,
  so it is never early and up to one interval late.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote, unquote

import httpx

from .backup.boot import schedulers_paused
from .capabilities import flag_allowed
from .graph import GraphError
from .m365 import M365Error, want_resource
from .m365_ops import OpError, _addr, _drive_path, _get, _id, _odata_str

log = logging.getLogger(__name__)

Deliver = Callable[[str, dict[str, Any]], Awaitable[int]]

MAIL_SELECT = "id,subject,from,receivedDateTime,isRead,hasAttachments,importance,conversationId"
SENT_SELECT = "id,subject,toRecipients,sentDateTime,hasAttachments,conversationId"
TEAMS_LOOKBACK = dt.timedelta(minutes=10)
MAX_FILE_EVENTS_PER_PASS = 200  # checked between pages: a page is never split
MAX_FILE_PAGES_PER_PASS = 10
MAX_STREAM_PAGES = 10
# The delta feed can show a new file a little late: one created up to this long before the
# previous pass, and not reported yet, still counts as "created".
FILE_CREATED_LOOKBACK = dt.timedelta(minutes=10)
EVENT_SELECT = "id,subject,start,end,location,organizer,isAllDay,isCancelled,isOnlineMeeting"
MAX_MAIL_PER_PASS = 25
MAIL_LOOKBACK = dt.timedelta(minutes=30)  # late-synced mail still arrives after the cursor
CAL_SEEN_KEEP = dt.timedelta(hours=1)


def _health_code(exc: Exception) -> str:
    """Short, non-secret reason shown to the user (``workflows.ed.trig.health.<code>``)."""
    if isinstance(exc, M365Error):
        return "expired" if exc.code == "not_connected" else "unavailable"
    status = getattr(exc, "status", 0)
    if status in (401, 403):
        return "denied"
    if status == 429:
        return "busy"
    if status == 404:
        return "not_found"
    return "unavailable" if status >= 500 or isinstance(exc, GraphError) else "failed"


def _utc(value: str) -> dt.datetime | None:
    """Graph date strings -> aware UTC (fractions of a second trimmed; naive = UTC)."""
    try:
        v = value.strip().replace("Z", "")
        if "." in v:
            v = v.split(".", 1)[0]
        return dt.datetime.fromisoformat(v).replace(tzinfo=dt.UTC)
    except (ValueError, AttributeError):
        return None


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _key(kind: str, *parts: Any) -> str:
    return f"{kind}:" + hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:40]


async def _folder_path(graph: Any, base: str, folder_id: str) -> str | None:
    """Path of a folder inside its library ("" = root, "A/B"); None when it no longer exists."""
    try:
        f = await _get(graph, f"{base}/items/{_id(folder_id, 'folder')}?$select=id,name,root,parentReference")
    except OpError as exc:
        if exc.status == 404:  # deleted together with its files
            return None
        raise
    if "root" in f:
        return ""
    above = str((f.get("parentReference") or {}).get("path") or "").partition("root:")[2]
    return "/".join(p for p in (unquote(above).strip("/"), str(f.get("name") or "")) if p)


class M365Poller:
    def __init__(
        self,
        ent: Any,
        deliver: Deliver,
        *,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self._ent = ent
        self._deliver = deliver
        self._clock = clock

    # lifecycle -------------------------------------------------------------------
    async def run_forever(self) -> None:
        while True:
            await asyncio.sleep(self._ent.m365_config().poll_interval_s)
            try:
                await self.poll_all()
            except Exception:  # noqa: BLE001 — the loop must outlive any one bad pass
                log.exception("m365 poll pass failed")

    async def poll_all(self) -> None:
        cfg = self._ent.m365_config()
        app_config = getattr(self._ent, "config", None)
        if app_config is not None and schedulers_paused(app_config.data_dir):
            return  # restore drill: never act on real mailboxes
        if not cfg.ready:
            return
        wants = self._ent.estore.m365_list_wants()
        if not wants:
            return
        async with self._ent.http_factory() as http:
            for user_id, want in wants:
                try:
                    await self._poll_user(http, user_id, want)
                except (M365Error, OpError) as exc:
                    log.info("m365 poll skipped for user %s: %s", user_id, getattr(exc, "code", exc))
                except Exception:  # noqa: BLE001 — one user's failure never stops the others
                    log.warning("m365 poll failed for user %s", user_id, exc_info=True)

    # per user --------------------------------------------------------------------
    def _eligible(self, user_id: str) -> bool:
        user = self._ent.store.get_user(user_id)
        if not user or user.get("status") != "active":
            return False
        if user.get("role") == "master":
            return True
        plan = self._ent.store.get_plan(str(user.get("plan_id") or ""))
        return flag_allowed(plan, "can_m365") and flag_allowed(plan, "can_workflows")

    async def _poll_user(self, http: httpx.AsyncClient, user_id: str, wants: list[dict[str, Any]]) -> None:
        if not self._eligible(user_id) or self._ent.estore.m365_get_token(user_id) is None:
            return
        graph, estore = self._ent.m365.graph_for(http, user_id), self._ent.estore
        me: list[str] = []  # looked up once, by the first source that needs it

        async def whoami() -> str:
            if not me:
                me.append(await self._me(graph))
            return me[0]

        jobs: dict[str, Callable[[], Awaitable[bool]]] = {}
        for w in wants:
            event, resource = w.get("event"), want_resource(w)
            if event == "mail.received":
                jobs[resource] = lambda: self._poll_mail(graph, user_id)
            elif event == "mail.sent":
                jobs[resource] = lambda: self._poll_sent(graph, user_id)
            elif event == "teams.message":
                if "teams" in self._ent.m365_config().active_packs:
                    jobs[resource] = lambda w=w: self._poll_teams(graph, user_id, w, whoami)
                else:
                    estore.m365_set_health(user_id, resource, "pack_disabled")
            elif event == "file.changed":
                jobs[resource] = lambda w=w: self._poll_files(graph, user_id, w, whoami)
        mbs = sorted({int(w["minutes_before"]) for w in wants
                      if w.get("event") == "calendar.upcoming" and isinstance(w.get("minutes_before"), int)})
        if mbs:
            jobs["calendar"] = lambda: self._poll_calendar(graph, user_id, mbs)
        for resource, job in jobs.items():
            try:
                accepted = await job()
                estore.m365_set_health(user_id, resource, "" if accepted else "worker")
            except M365Error as exc:
                if exc.code == "not_connected":
                    raise  # nothing else of this user can work; the session state is already recorded
                log.info("m365 poll: %s of user %s failed: %s", resource.split(":")[0], user_id, exc.code)
                estore.m365_set_health(user_id, resource, _health_code(exc))
            except (OpError, GraphError) as exc:
                log.info("m365 poll: %s of user %s failed: status=%s code=%s request-id=%s",
                         resource.split(":")[0], user_id, exc.status,
                         getattr(exc, "graph_code", "") or "-", getattr(exc, "request_id", "") or "-")
                estore.m365_set_health(user_id, resource, _health_code(exc))
            except Exception as exc:  # noqa: BLE001 — a bug in one source must not silence the others
                log.warning("m365 poll: %s of user %s failed", resource.split(":")[0], user_id, exc_info=True)
                estore.m365_set_health(user_id, resource, _health_code(exc))

    async def _me(self, graph: Any) -> str:
        return str((await _get(graph, "/me?$select=id")).get("id") or "")

    async def _send(self, user_id: str, event: str, key: str, payload: dict[str, Any]) -> bool:
        try:
            status = await self._deliver(
                user_id, {"event": event, "idempotency_key": key, "payload": payload}
            )
        except httpx.HTTPError as exc:  # timed out or unreachable: the same as refusing (the key dedupes)
            log.info("m365 poll: worker of user %s did not take the event: %s", user_id, type(exc).__name__)
            return False
        return status in (200, 202)

    # message streams (mail, sent mail, Teams) --------------------------------------------
    async def _poll_stream(
        self, graph: Any, user_id: str, *, resource: str, url: Callable[[str], str], event: str,
        key_kind: str, lookback: dt.timedelta, time_field: Callable[[dict[str, Any]], str],
        build: Callable[[dict[str, Any], dt.datetime], dict[str, Any] | None], newest_first: bool = False,
    ) -> bool:
        """One cursor + seen-set per resource: the first pass records "now" (nothing replays);
        later passes deliver items newer than the window that the worker has not accepted yet.
        ``newest_first``: the feed cannot be filtered by time, so page back until the window starts.
        False = the worker is not accepting events."""
        store, now = self._ent.estore, self._clock()
        cur = store.m365_get_cursor(user_id, resource)
        if cur is None:  # first pass: remember "now", replay nothing
            store.m365_put_cursor(user_id, resource, {"t": _iso(now), "seen": {}})
            return True
        newest = _utc(str(cur.get("t", ""))) or now
        seen: dict[str, str] = {k: v for k, v in dict(cur.get("seen") or {}).items() if isinstance(v, str)}
        window = newest - lookback
        rows: list[tuple[dt.datetime, dict[str, Any]]] = []
        link, gap = url(_iso(window)), False
        for page in range(MAX_STREAM_PAGES):
            data = await _get(graph, link)
            fresh = 0
            for m in data.get("value", []):
                at = _utc(str(time_field(m) or ""))
                if str(m.get("id") or "") and at is not None:
                    rows.append((at, m))
                    fresh += at >= window
            link = str(data.get("@odata.nextLink") or "")
            if not (newest_first and link and fresh):
                break
            gap = page == MAX_STREAM_PAGES - 1  # more than we read: the oldest ones are lost
        if gap:
            log.warning("m365 poll: too many new items in one %s of user %s", resource.split(":")[0], user_id)
            store.m365_set_health(user_id, resource, gap=True)
        sent, accepted = 0, True
        for at, m in sorted(rows, key=lambda r: r[0]):
            mid = str(m.get("id"))
            if mid in seen or at < window:
                continue  # (replay is impossible: older than the window or already delivered)
            if sent >= MAX_MAIL_PER_PASS:
                break  # the rest comes with the next pass (cursor stays behind them)
            payload = build(m, at)
            if payload is None:
                seen[mid] = _iso(at)  # not an event (system message...): never look at it again
                continue
            if not await self._send(user_id, event, _key(key_kind, mid), payload):
                accepted = False
                break  # worker not accepting: retry from here next pass
            seen[mid] = _iso(at)
            newest = max(newest, at)
            sent += 1
        # an id older than the next window start can never be fetched again: drop it
        horizon = newest - lookback
        seen = {k: v for k, v in seen.items() if (_utc(v) or now) >= horizon}
        store.m365_put_cursor(user_id, resource, {"t": _iso(newest), "seen": seen})
        return accepted

    async def _poll_mail(self, graph: Any, user_id: str) -> bool:
        def url(since: str) -> str:
            return (
                f"/me/mailFolders/inbox/messages?$select={MAIL_SELECT}&$top=200"
                f"&$orderby=receivedDateTime asc&$filter="
                + quote(f"receivedDateTime ge {_odata_str(since)}", safe="")
            ).replace(" ", "%20")

        def build(m: dict[str, Any], at: dt.datetime) -> dict[str, Any]:
            sender = _addr(m.get("from"))
            return {
                "id": str(m.get("id")), "subject": str(m.get("subject") or ""), "from_name": sender["name"],
                "from_address": sender["email"], "received_at": _iso(at),
                "has_attachments": bool(m.get("hasAttachments")), "is_read": bool(m.get("isRead")),
                "importance": str(m.get("importance") or "normal").lower(),
                "conversation_id": str(m.get("conversationId") or ""),
            }

        return await self._poll_stream(
            graph, user_id, resource="mail", url=url, event="mail.received", key_kind="mail",
            lookback=MAIL_LOOKBACK, time_field=lambda m: m.get("receivedDateTime"), build=build)

    async def _poll_sent(self, graph: Any, user_id: str) -> bool:
        def url(since: str) -> str:
            return (
                f"/me/mailFolders/sentitems/messages?$select={SENT_SELECT}&$top=200"
                f"&$orderby=sentDateTime asc&$filter="
                + quote(f"sentDateTime ge {_odata_str(since)}", safe="")
            ).replace(" ", "%20")

        def build(m: dict[str, Any], at: dt.datetime) -> dict[str, Any]:
            to = [a["email"] for a in map(_addr, m.get("toRecipients") or []) if a["email"]]
            return {
                "id": str(m.get("id")), "subject": str(m.get("subject") or ""), "to": to[:10],
                "to_count": len(to), "sent_at": _iso(at), "has_attachments": bool(m.get("hasAttachments")),
                "conversation_id": str(m.get("conversationId") or ""),
            }

        return await self._poll_stream(
            graph, user_id, resource="mail_sent", url=url, event="mail.sent", key_kind="sent",
            lookback=MAIL_LOOKBACK, time_field=lambda m: m.get("sentDateTime"), build=build)

    # Teams -------------------------------------------------------------------------------
    async def _poll_teams(
        self, graph: Any, user_id: str, want: dict[str, Any], whoami: Callable[[], Awaitable[str]],
    ) -> bool:
        me, resource = await whoami(), want_resource(want)
        if want.get("chat_id"):
            chat = str(want["chat_id"])
            ids = {"chat_id": chat}
            path = f"/chats/{_id(chat, 'chat_id')}/messages?$top=50&$orderby=createdDateTime desc"
        else:
            team, chan = str(want.get("team_id") or ""), str(want.get("channel_id") or "")
            ids = {"team_id": team, "channel_id": chan}
            path = f"/teams/{_id(team, 'team_id')}/channels/{_id(chan, 'channel_id')}/messages?$top=50"

        def build(m: dict[str, Any], at: dt.datetime) -> dict[str, Any] | None:
            if m.get("messageType") != "message" or m.get("deletedDateTime"):
                return None
            sender = (m.get("from") or {}).get("user") or {}
            mentions = [((x.get("mentioned") or {}).get("user") or {}).get("id") for x in m.get("mentions") or []]
            return {
                **ids, "id": str(m.get("id")), "from_name": str(sender.get("displayName") or ""),
                "from_me": bool(me) and sender.get("id") == me, "created_at": _iso(at),
                "mentions_me": bool(me) and me in mentions,
                "has_attachments": bool(m.get("attachments")), "importance": str(m.get("importance") or "normal"),
            }

        return await self._poll_stream(
            graph, user_id, resource=resource, url=lambda _since: path.replace(" ", "%20"),
            event="teams.message", key_kind=resource, lookback=TEAMS_LOOKBACK,
            time_field=lambda m: m.get("createdDateTime"), build=build, newest_first=True)

    # files (drive delta) -----------------------------------------------------------------
    async def _poll_files(
        self, graph: Any, user_id: str, want: dict[str, Any], whoami: Callable[[], Awaitable[str]],
    ) -> bool:
        store, now = self._ent.estore, self._clock()
        drive = str(want.get("drive_id") or "")
        base, resource = _drive_path({"drive_id": drive}), want_resource(want)

        async def start_from_now() -> None:
            data = await _get(graph, f"{base}/root/delta?token=latest")
            link = str(data.get("@odata.deltaLink") or "")
            if link:
                store.m365_put_cursor(user_id, resource, {"link": link, "at": _iso(now), "since": _iso(now)})

        cur = store.m365_get_cursor(user_id, resource)
        if cur is None or not cur.get("link"):
            await start_from_now()
            return True
        me = await whoami()
        url, delivered = str(cur["link"]), 0
        # A cursor written before `kind` existed has no times: files up to now count as modified.
        since = _utc(str(cur.get("since") or "")) or now
        prev = _utc(str(cur.get("at") or "")) or now  # end of the last COMPLETE pass
        new_from = max(since, prev - FILE_CREATED_LOOKBACK)
        reported: dict[str, str] = dict(cur.get("created") or {})  # ids already sent as created
        folders: dict[str, str | None] = {}
        for _ in range(MAX_FILE_PAGES_PER_PASS):
            try:
                data = await _get(graph, url)
            except OpError as exc:
                if exc.status not in (400, 410):  # 410 resyncRequired / 400: the link is no longer valid
                    raise
                log.warning("m365 file.changed: change feed of a library of user %s expired; restarting", user_id)
                await start_from_now()
                store.m365_set_health(user_id, resource, gap=True)
                return True
            for it in data.get("value", []):
                if "folder" in it or "root" in it or not it.get("id"):
                    continue  # only files are events
                deleted = "deleted" in it
                by = ((it.get("lastModifiedBy") or {}).get("user") or {})
                when = str(it.get("lastModifiedDateTime") or "")
                born = _utc(str(it.get("createdDateTime") or ""))
                fid, new = str(it["id"]), False
                if deleted:
                    kind = "deleted"
                elif born is not None and born >= new_from and fid not in reported:
                    kind, new = "created", True
                else:
                    kind = "modified"
                parent = str((it.get("parentReference") or {}).get("id") or "")
                if parent not in folders:
                    folders[parent] = await _folder_path(graph, base, parent) if parent else None
                payload = {
                    "id": fid, "drive_id": drive, "name": str(it.get("name") or ""),
                    "change": "deleted" if deleted else "changed", "kind": kind, "modified_at": when or _iso(now),
                    "modified_by": str(by.get("displayName") or ""), "by_me": bool(me) and by.get("id") == me,
                    "size": int(it.get("size") or 0), "link": str(it.get("webUrl") or ""),
                }
                if folders[parent] is not None:  # "" = the library root; absent = unknown
                    payload["folder"] = folders[parent]
                # no date (a deletion): the page's own link keeps the key stable when it is retried
                key = _key("file", drive, it["id"], when or url, payload["change"], it.get("cTag") or "")
                if not await self._send(user_id, "file.changed", key, payload):
                    return False  # keep the link of this page: it is retried whole (the key dedupes)
                delivered += 1
                if new and born is not None:
                    reported[fid] = _iso(born)
            url = str(data.get("@odata.nextLink") or "")
            link = url or str(data.get("@odata.deltaLink") or "")
            if not link:
                return True
            keep_from = (prev if url else now) - FILE_CREATED_LOOKBACK
            store.m365_put_cursor(user_id, resource, {
                "link": link, "at": _iso(prev if url else now), "since": _iso(since),
                "created": {k: v for k, v in reported.items() if (_utc(v) or now) >= keep_from}})
            if not url or delivered >= MAX_FILE_EVENTS_PER_PASS:
                break  # done, or the rest comes with the next pass
        return True

    # calendar --------------------------------------------------------------------
    async def _poll_calendar(self, graph: Any, user_id: str, mbs: list[int]) -> bool:
        store, now = self._ent.estore, self._clock()
        cur = store.m365_get_cursor(user_id, "calendar") or {}
        seen: dict[str, str] = {k: v for k, v in dict(cur.get("seen") or {}).items() if isinstance(v, str)}
        end = now + dt.timedelta(minutes=max(mbs))
        url = (
            f"/me/calendarView?startDateTime={quote(_iso(now), safe='')}&endDateTime={quote(_iso(end), safe='')}"
            f"&$select={EVENT_SELECT}&$orderby=start/dateTime&$top=100"
        )
        accepted = True
        data = await _get(graph, url, {"Prefer": 'outlook.timezone="UTC"'})
        for e in data.get("value", []):
            eid = str(e.get("id") or "")
            start = _utc(str((e.get("start") or {}).get("dateTime") or ""))
            if not eid or start is None or e.get("isCancelled") or e.get("isAllDay"):
                continue
            until = (start - now).total_seconds()
            if until <= 0:
                continue
            for mb in mbs:
                if until > mb * 60:
                    continue
                key = _key("cal", eid, _iso(start), mb)
                if key in seen:
                    continue
                org = _addr(e.get("organizer"))
                payload = {
                    "id": eid, "subject": str(e.get("subject") or ""), "start": _iso(start),
                    "end": _iso(_utc(str((e.get("end") or {}).get("dateTime") or "")) or start),
                    "location": str((e.get("location") or {}).get("displayName") or ""),
                    "organizer": org["email"] or org["name"], "is_online": bool(e.get("isOnlineMeeting")),
                    "minutes_before": mb,
                }
                if await self._send(user_id, "calendar.upcoming", key, payload):
                    seen[key] = _iso(start)
                else:
                    accepted = False
        horizon = now - CAL_SEEN_KEEP
        seen = {k: v for k, v in seen.items() if (_utc(v) or now) >= horizon}
        store.m365_put_cursor(user_id, "calendar", {"seen": seen})
        return accepted
