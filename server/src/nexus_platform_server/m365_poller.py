# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 event poller for workflow triggers (``mail.received``, ``calendar.upcoming``).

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
from urllib.parse import quote

import httpx

from .capabilities import flag_allowed
from .m365 import M365Error
from .m365_ops import OpError, _addr, _get, _odata_str

log = logging.getLogger(__name__)

Deliver = Callable[[str, dict[str, Any]], Awaitable[int]]

MAIL_SELECT = "id,subject,from,receivedDateTime,isRead,hasAttachments,importance,conversationId"
EVENT_SELECT = "id,subject,start,end,location,organizer,isAllDay,isCancelled,isOnlineMeeting"
MAX_MAIL_PER_PASS = 25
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
        events = {str(w.get("event")) for w in wants}
        if "mail.received" in events:
            await self._poll_mail(graph, user_id)
        mbs = sorted({int(w["minutes_before"]) for w in wants
                      if w.get("event") == "calendar.upcoming" and isinstance(w.get("minutes_before"), int)})
        if mbs:
            await self._poll_calendar(graph, user_id, mbs)

    async def _send(self, user_id: str, event: str, key: str, payload: dict[str, Any]) -> bool:
        status = await self._deliver(
            user_id, {"event": event, "idempotency_key": key, "payload": payload}
        )
        return status in (200, 202)

    # mail ------------------------------------------------------------------------
    async def _poll_mail(self, graph: Any, user_id: str) -> None:
        store, now = self._ent.estore, self._clock()
        cur = store.m365_get_cursor(user_id, "mail")
        if cur is None:  # first pass: remember "now", replay nothing
            store.m365_put_cursor(user_id, "mail", {"t": _iso(now), "seen": {}})
            return
        newest = _utc(str(cur.get("t", ""))) or now
        seen: dict[str, str] = {k: v for k, v in dict(cur.get("seen") or {}).items() if isinstance(v, str)}
        window = newest - MAIL_LOOKBACK
        since = _iso(window)
        url = (
            f"/me/mailFolders/inbox/messages?$select={MAIL_SELECT}&$top=200"
            f"&$orderby=receivedDateTime asc&$filter="
            + quote(f"receivedDateTime ge {_odata_str(since)}", safe="")
        ).replace(" ", "%20")
        data = await _get(graph, url)
        sent = 0
        for m in data.get("value", []):
            mid, received = str(m.get("id") or ""), str(m.get("receivedDateTime") or "")
            at = _utc(received)
            if not mid or at is None or mid in seen or at < window:
                continue  # (the filter already excludes older mail; this keeps replay impossible)
            if sent >= MAX_MAIL_PER_PASS:
                break  # the rest comes with the next pass (cursor stays behind them)
            sender = _addr(m.get("from"))
            payload = {
                "id": mid, "subject": str(m.get("subject") or ""), "from_name": sender["name"],
                "from_address": sender["email"], "received_at": _iso(at),
                "has_attachments": bool(m.get("hasAttachments")), "is_read": bool(m.get("isRead")),
                "importance": str(m.get("importance") or "normal").lower(),
                "conversation_id": str(m.get("conversationId") or ""),
            }
            if not await self._send(user_id, "mail.received", _key("mail", mid), payload):
                break  # worker not accepting: retry from here next pass
            seen[mid] = _iso(at)
            newest = max(newest, at)
            sent += 1
        # an id older than the next window start can never be fetched again: drop it
        horizon = newest - MAIL_LOOKBACK
        seen = {k: v for k, v in seen.items() if (_utc(v) or now) >= horizon}
        store.m365_put_cursor(user_id, "mail", {"t": _iso(newest), "seen": seen})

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
