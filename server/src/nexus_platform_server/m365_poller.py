# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 event poller for workflow triggers (``mail.received``, ``mail.sent``,
``calendar.upcoming``, ``teams.message``, ``file.changed``).

The gateway is the only place that holds Graph tokens, so it polls on behalf of each
user whose workflows declared a need (``PUT /internal/m365/triggers``, table
``m365_wants``) and queues plain events for them (``events/``).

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
* ``file.changed`` uses the drive delta feed (first pass = "start from now"); the delta link only
  advances once every event of the pass was accepted. The feed says neither *how* a file changed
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
from .events.turns import Turn, always
from .capabilities import flag_allowed
from .m365 import M365Error
from .m365_ops import SHARED_MAIL_SCOPES, OpError, _addr, _box, _drive_path, _get, _id, _odata_str

log = logging.getLogger(__name__)

Deliver = Callable[[str, dict[str, Any]], Awaitable[int]]

MAIL_SELECT = "id,subject,from,receivedDateTime,isRead,hasAttachments,importance,conversationId"
SENT_SELECT = "id,subject,toRecipients,sentDateTime,hasAttachments,conversationId"
TEAMS_LOOKBACK = dt.timedelta(minutes=10)
MAX_FILE_EVENTS_PER_PASS = 200  # soft: the pass ends at the page that reaches it
MAX_DELTA_PAGES = 50  # pages can come back empty
# The delta feed can show a new file a little late: one created up to this long before the
# previous pass, and not reported yet, still counts as "created".
FILE_CREATED_LOOKBACK = dt.timedelta(minutes=10)
EVENT_SELECT = "id,subject,start,end,location,organizer,isAllDay,isCancelled,isOnlineMeeting"
MAX_MAIL_PER_PASS = 25
MAX_TEXT = 300  # subjects, names and places are written by outsiders; the worker caps the whole event
_FREE_TEXT = ("subject", "from_name", "from_address", "location", "organizer", "name", "modified_by")
MAIL_LOOKBACK = dt.timedelta(minutes=30)  # late-synced mail still arrives after the cursor
CAL_SEEN_KEEP = dt.timedelta(hours=1)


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


async def _read_delta(graph: Any, url: str) -> tuple[list[dict[str, Any]], str, bool]:
    """Whole pages of a delta feed until there are enough items for one pass. Returns
    ``(items, link to continue from, more is waiting)``; nothing read is ever dropped."""
    items: list[dict[str, Any]] = []
    for _ in range(MAX_DELTA_PAGES):
        data = await _get(graph, url)
        items += data.get("value", [])
        url = str(data.get("@odata.nextLink") or "")
        if not url:
            return items, str(data.get("@odata.deltaLink") or ""), False
        if len(items) >= MAX_FILE_EVENTS_PER_PASS:
            break
    return items, url, True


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
    async def run_forever(self, turn: Turn = always) -> None:
        while True:
            await asyncio.sleep(self._ent.m365_config().poll_interval_s)
            try:
                with turn() as mine:  # one poller per home: see events/turns.py
                    if mine:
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
        graph = self._ent.m365.graph_for(http, user_id)
        jobs: list[Callable[[], Awaitable[None]]] = []
        me = ""

        async def with_me(want: dict[str, Any], poll: Callable[..., Awaitable[None]]) -> None:
            nonlocal me
            me = me or await self._me(graph)  # asked once per pass, inside the job that needs it
            await poll(graph, user_id, want, me)

        shared_on = "shared_mail" in self._ent.m365_config().active_packs and any(
            self._ent.m365.has_scope(user_id, s) for s in SHARED_MAIL_SCOPES["mail_search"])
        for w in wants:  # one feed per mailbox ("" = the user's own)
            poll = {"mail.received": self._poll_mail, "mail.sent": self._poll_sent}.get(str(w.get("event")))
            box = str(w.get("mailbox") or "")
            if poll and (not box or shared_on):
                jobs.append(lambda poll=poll, box=box: poll(graph, user_id, box))
        teams = [w for w in wants if w.get("event") == "teams.message"]
        if teams and "teams" in self._ent.m365_config().active_packs:
            for w in teams:
                jobs.append(lambda w=w: with_me(w, self._poll_teams))
        for w in wants:
            if w.get("event") == "file.changed":
                jobs.append(lambda w=w: with_me(w, self._poll_files))
        mbs = sorted({int(w["minutes_before"]) for w in wants
                      if w.get("event") == "calendar.upcoming" and isinstance(w.get("minutes_before"), int)})
        if mbs:
            jobs.append(lambda: self._poll_calendar(graph, user_id, mbs))
        for job in jobs:  # one resource failing (403, throttled) never stops the others
            try:
                await job()
            except (M365Error, OpError) as exc:
                log.info("m365 poll skipped for user %s: %s", user_id, getattr(exc, "code", exc))
            except Exception:  # noqa: BLE001
                log.warning("m365 poll failed for user %s", user_id, exc_info=True)

    async def _me(self, graph: Any) -> str:
        return str((await _get(graph, "/me?$select=id")).get("id") or "")

    async def _send(self, user_id: str, event: str, key: str, payload: dict[str, Any]) -> bool:
        payload = {k: v[:MAX_TEXT] if k in _FREE_TEXT else v for k, v in payload.items()}
        status = await self._deliver(
            user_id, {"event": event, "idempotency_key": key, "payload": payload}
        )
        if status in (413, 422):  # it will never be accepted: retrying would block everything after it
            log.warning("m365 event %s dropped: the worker answered %s", event, status)
            return True
        return status in (200, 202)

    # message streams (mail, sent mail, Teams) --------------------------------------------
    async def _poll_stream(
        self, graph: Any, user_id: str, *, resource: str, url: Callable[[str], str], event: str,
        key_kind: str, lookback: dt.timedelta, time_field: Callable[[dict[str, Any]], str],
        build: Callable[[dict[str, Any], dt.datetime], dict[str, Any] | None],
    ) -> None:
        """One cursor + seen-set per resource: the first pass records "now" (nothing replays);
        later passes deliver items newer than the window that the worker has not accepted yet."""
        store, now = self._ent.estore, self._clock()
        cur = store.m365_get_cursor(user_id, resource)
        if cur is None:  # first pass: remember "now", replay nothing
            store.m365_put_cursor(user_id, resource, {"t": _iso(now), "since": _iso(now), "seen": {}})
            return
        newest = _utc(str(cur.get("t", ""))) or now
        seen: dict[str, str] = {k: v for k, v in dict(cur.get("seen") or {}).items() if isinstance(v, str)}
        since = str(cur.get("since") or "")  # the lookback never reaches behind the first pass
        window = max(newest - lookback, _utc(since) or newest - lookback)
        data = await _get(graph, url(_iso(window)))
        rows = []
        for m in data.get("value", []):
            at = _utc(str(time_field(m) or ""))
            if str(m.get("id") or "") and at is not None:
                rows.append((at, m))
        sent = 0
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
                break  # worker not accepting: retry from here next pass
            seen[mid] = _iso(at)
            newest = max(newest, at)
            sent += 1
        # an id older than the next window start can never be fetched again: drop it
        horizon = newest - lookback
        seen = {k: v for k, v in seen.items() if (_utc(v) or now) >= horizon}
        store.m365_put_cursor(user_id, resource, {"t": _iso(newest), "since": since, "seen": seen})

    async def _poll_mail(self, graph: Any, user_id: str, box: str = "") -> None:
        def url(since: str) -> str:
            return (
                f"{_box({'mailbox': box})}/mailFolders/inbox/messages?$select={MAIL_SELECT}&$top=200"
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
                **({"mailbox": box} if box else {}),
            }

        await self._poll_stream(
            graph, user_id, resource=f"mail:{box}" if box else "mail", url=url, event="mail.received",
            key_kind=f"mail:{box}" if box else "mail",
            lookback=MAIL_LOOKBACK, time_field=lambda m: m.get("receivedDateTime"), build=build)

    async def _poll_sent(self, graph: Any, user_id: str, box: str = "") -> None:
        def url(since: str) -> str:
            return (
                f"{_box({'mailbox': box})}/mailFolders/sentitems/messages?$select={SENT_SELECT}&$top=200"
                f"&$orderby=sentDateTime asc&$filter="
                + quote(f"sentDateTime ge {_odata_str(since)}", safe="")
            ).replace(" ", "%20")

        def build(m: dict[str, Any], at: dt.datetime) -> dict[str, Any]:
            to = [a["email"][:MAX_TEXT] for a in map(_addr, m.get("toRecipients") or []) if a["email"]]
            return {
                "id": str(m.get("id")), "subject": str(m.get("subject") or ""), "to": to[:10],
                "to_count": len(to), "sent_at": _iso(at), "has_attachments": bool(m.get("hasAttachments")),
                "conversation_id": str(m.get("conversationId") or ""),
                **({"mailbox": box} if box else {}),
            }

        await self._poll_stream(
            graph, user_id, resource=f"mail_sent:{box}" if box else "mail_sent", url=url, event="mail.sent",
            key_kind=f"sent:{box}" if box else "sent",
            lookback=MAIL_LOOKBACK, time_field=lambda m: m.get("sentDateTime"), build=build)

    # Teams -------------------------------------------------------------------------------
    async def _poll_teams(self, graph: Any, user_id: str, want: dict[str, Any], me: str) -> None:
        if want.get("chat_id"):
            chat = str(want["chat_id"])
            resource, ids = f"teams:chat:{chat}", {"chat_id": chat}
            path = f"/chats/{_id(chat, 'chat_id')}/messages?$top=20&$orderby=createdDateTime desc"
        else:
            team, chan = str(want.get("team_id") or ""), str(want.get("channel_id") or "")
            resource, ids = f"teams:channel:{team}:{chan}", {"team_id": team, "channel_id": chan}
            path = f"/teams/{_id(team, 'team_id')}/channels/{_id(chan, 'channel_id')}/messages?$top=20"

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

        await self._poll_stream(
            graph, user_id, resource=resource, url=lambda _since: path.replace(" ", "%20"),
            event="teams.message", key_kind=resource, lookback=TEAMS_LOOKBACK,
            time_field=lambda m: m.get("createdDateTime"), build=build)

    # files (drive delta) -----------------------------------------------------------------
    async def _poll_files(self, graph: Any, user_id: str, want: dict[str, Any], me: str) -> None:
        store, now = self._ent.estore, self._clock()
        drive = str(want.get("drive_id") or "")
        base = _drive_path({"drive_id": drive})
        resource = f"files:{drive}"
        cur = store.m365_get_cursor(user_id, resource)
        if cur is None or not cur.get("link"):  # first pass: start the feed from NOW
            data = await _get(graph, f"{base}/root/delta?token=latest")
            link = str(data.get("@odata.deltaLink") or "")
            if link:
                store.m365_put_cursor(user_id, resource, {"link": link, "at": _iso(now), "since": _iso(now)})
            return
        try:
            items, link, backlog = await _read_delta(graph, str(cur["link"]))
        except OpError as exc:
            if exc.status != 410 and exc.graph_code != "syncStateNotFound":
                raise
            recovered = await self._recover_delta(graph, user_id, resource, base, str(cur.get("at") or ""))
            if recovered is None:
                return
            items, link, backlog = recovered
        if not link:
            return
        # A cursor written before `kind` existed has no times: files up to now count as modified.
        since = _utc(str(cur.get("since") or "")) or now
        prev = _utc(str(cur.get("at") or "")) or now
        new_from = max(since, prev - FILE_CREATED_LOOKBACK)
        reported: dict[str, str] = dict(cur.get("created") or {})  # ids already sent as created
        created_now: dict[str, str] = {}
        folders: dict[str, str | None] = {}
        for it in items:
            if "folder" in it or "root" in it or not it.get("id"):
                continue  # only files are events
            deleted = "deleted" in it
            by = ((it.get("lastModifiedBy") or {}).get("user") or {})
            when = str(it.get("lastModifiedDateTime") or _iso(now))
            born = _utc(str(it.get("createdDateTime") or ""))
            fid = str(it["id"])
            if deleted:
                kind = "deleted"
            elif born is not None and born >= new_from and fid not in reported:
                kind, created_now[fid] = "created", _iso(born)
            else:
                kind = "modified"
            parent = str((it.get("parentReference") or {}).get("id") or "")
            if parent not in folders:
                folders[parent] = await _folder_path(graph, base, parent) if parent else None
            payload = {
                "id": str(it["id"]), "drive_id": drive, "name": str(it.get("name") or ""),
                "change": "deleted" if deleted else "changed", "kind": kind, "modified_at": when,
                "modified_by": str(by.get("displayName") or ""), "by_me": bool(me) and by.get("id") == me,
                "size": int(it.get("size") or 0), "link": str(it.get("webUrl") or ""),
            }
            if folders[parent] is not None:  # "" = the library root; absent = unknown
                payload["folder"] = folders[parent]
            key = _key("file", drive, it["id"], when, payload["change"], it.get("cTag") or "")
            if not await self._send(user_id, "file.changed", key, payload):
                return  # keep the old delta link: the whole batch is retried (the key dedupes)
        # While catching up, "at" stays at the last complete pass: it decides what counts as
        # created, and is where an expired link recovers from.
        recent = {**reported, **created_now}
        if not backlog:
            recent = {k: v for k, v in recent.items() if (_utc(v) or now) >= now - FILE_CREATED_LOOKBACK}
        store.m365_put_cursor(user_id, resource, {
            "link": link, "at": _iso(prev if backlog else now), "since": _iso(since), "created": recent})

    async def _recover_delta(
        self, graph: Any, user_id: str, resource: str, base: str, at: str,
    ) -> tuple[list[dict[str, Any]], str, bool] | None:
        """The delta link expired: ask for the changes since the last complete pass (SharePoint
        and OneDrive for Business accept a timestamp as the token); failing that, start again
        from now (None) and say so."""
        if at:
            try:
                return await _read_delta(graph, f"{base}/root/delta?token={quote(at, safe='')}")
            except OpError as exc:
                if exc.status not in (400, 404, 410):
                    raise  # transient: keep the cursor and try again
        log.warning("m365 file.changed: the delta link of %s (user %s) expired; changes since %s may "
                    "have been missed", resource, user_id, at or "the last pass")
        data = await _get(graph, f"{base}/root/delta?token=latest")
        link, now = str(data.get("@odata.deltaLink") or ""), _iso(self._clock())
        if link:
            self._ent.estore.m365_put_cursor(user_id, resource, {"link": link, "at": now, "since": now})
        return None

    # calendar --------------------------------------------------------------------
    async def _poll_calendar(self, graph: Any, user_id: str, mbs: list[int]) -> None:
        store, now = self._ent.estore, self._clock()
        cur = store.m365_get_cursor(user_id, "calendar") or {}
        seen: dict[str, str] = {k: v for k, v in dict(cur.get("seen") or {}).items() if isinstance(v, str)}
        end = now + dt.timedelta(minutes=max(mbs))
        url = (
            f"/me/calendarView?startDateTime={quote(_iso(now), safe='')}&endDateTime={quote(_iso(end), safe='')}"
            f"&$select={EVENT_SELECT}&$orderby=start/dateTime&$top=100"
        )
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
        horizon = now - CAL_SEEN_KEEP
        seen = {k: v for k, v in seen.items() if (_utc(v) or now) >= horizon}
        store.m365_put_cursor(user_id, "calendar", {"seen": seen})
