# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Gmail and Calendar operations as one connected Google account.

``OPS`` (here and in ``google_ops_files``, merged by the route) is the allowlist: each entry says which scopes (any of) the account must have
granted, whether it changes data, and which admin pack it belongs to. Writes also need the
admin's ``allow_write`` (enforced by the route) and the human's approval (asked by the
worker before it calls).

Results are shaped for an LLM: few fields, plain text, truncated.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import datetime as dt
import html
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import getaddresses, parseaddr
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .enterprise_config import _G
from .google_client import GoogleClient, GoogleOpError
from .kb_extract_child import extract_in_child
from .kb_extractors import SUPPORTED, ExtractError
from .m365_ops import MAX_RECIPIENTS, _emails, _html_text, _id, _limit, _text
from .rich_text import is_markdown, to_html

Args = dict[str, Any]
MAX_BATCH = 50
_FANOUT = 8  # parallel requests to Google per operation


@dataclass(frozen=True)
class Op:
    run: Callable[[GoogleClient, Args], Awaitable[dict[str, Any]]]
    scopes: tuple[str, ...]  # any of them is enough
    write: bool = False
    pack: str = ""


async def gather(items: list[Any], fn: Callable[[Any], Awaitable[Any]]) -> list[Any]:
    gate = asyncio.Semaphore(_FANOUT)

    async def one(item: Any) -> Any:
        async with gate:
            return await fn(item)

    return list(await asyncio.gather(*(one(i) for i in items)))


async def extract(name: str, data: bytes) -> dict[str, Any]:
    if not name.lower().endswith(SUPPORTED):
        raise GoogleOpError(f"unsupported file type (supported: {', '.join(SUPPORTED)})")
    try:
        text = await extract_in_child(name, data)
    except ExtractError as exc:
        raise GoogleOpError(f"could not extract text: {exc}", 422) from exc
    content, truncated = _text(text)
    return {"content": content, "truncated": truncated}


# --- Gmail ------------------------------------------------------------------------

_LABELS = {
    "inbox": "INBOX", "sent": "SENT", "drafts": "DRAFT", "draft": "DRAFT", "trash": "TRASH", "spam": "SPAM",
    "junk": "SPAM", "starred": "STARRED", "important": "IMPORTANT", "unread": "UNREAD",
}
_ASSIGNABLE = {"INBOX", "STARRED", "IMPORTANT", "UNREAD"}  # moving to trash/spam has its own op
_HIDDEN_HTML = re.compile(r"(?is)<(style|script|head|title)\b.*?</\1\s*>")


def _headers(m: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in (m.get("payload") or {}).get("headers") or []:
        out.setdefault(str(h.get("name") or "").lower(), str(h.get("value") or ""))
    return out


def _person(value: str) -> dict[str, str]:
    name, email = parseaddr(value)
    return {"name": name, "email": email}


def _people(value: str) -> list[dict[str, str]]:
    return [{"name": n, "email": e} for n, e in getaddresses([value]) if e]


def _millis(m: dict[str, Any]) -> str:
    try:
        at = dt.datetime.fromtimestamp(int(m.get("internalDate") or 0) / 1000, dt.UTC)
    except (ValueError, OverflowError):
        return ""
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def _link(g: GoogleClient, mid: Any) -> str:
    return f"https://mail.google.com/mail/?authuser={quote(g.email, safe='@')}#all/{mid}"


async def _meta(g: GoogleClient, mid: str, *names: str) -> dict[str, Any]:
    return await g.get("gmail", f"/messages/{_id(mid, 'id')}", format="metadata",
                       metadataHeaders=list(names or ("Subject", "From", "To")))


def _summary(g: GoogleClient, m: dict[str, Any]) -> dict[str, Any]:
    h, labels = _headers(m), m.get("labelIds") or []
    return {
        "id": m.get("id"), "thread_id": m.get("threadId"), "subject": h.get("subject", ""),
        "from": _person(h.get("from", "")), "received": _millis(m),
        "preview": _html_text(m.get("snippet"))[:300], "unread": "UNREAD" in labels, "labels": labels,
        # the metadata format has no parts list; mixed is how mail with attachments is built
        "has_attachments": (m.get("payload") or {}).get("mimeType") == "multipart/mixed",
        "link": _link(g, m.get("id")),
    }


async def _label_ids(g: GoogleClient, wanted: list[str], *, assignable: bool = False) -> list[str]:
    """Names (any case) or ids -> ids. Custom labels are looked up."""
    out, custom = [], None
    for raw in wanted:
        system = _LABELS.get(raw.casefold(), raw if raw in _LABELS.values() else "")
        if system:
            if assignable and system not in _ASSIGNABLE:
                raise GoogleOpError(f"label '{raw}' cannot be set here")
            out.append(system)
            continue
        if custom is None:
            custom = [x for x in (await g.get("gmail", "/labels")).get("labels") or [] if x.get("type") == "user"]
        hit = next((x["id"] for x in custom
                    if x.get("id") == raw or str(x.get("name")).casefold() == raw.casefold()), None)
        if hit is None:
            raise GoogleOpError(f"no label named '{raw[:80]}' (see action=labels)", 404)
        out.append(hit)
    return out


async def gmail_search(g: GoogleClient, a: Args) -> dict[str, Any]:
    query = [str(a.get("query") or "").strip()]
    if a.get("since"):
        query.append(f"after:{int(when(a['since'], 'UTC').timestamp())}")
    if a.get("unread_only"):
        query.append("is:unread")
    label = str(a.get("label") or "").strip()
    ids = await _label_ids(g, [label]) if label else None
    found = await g.get(
        "gmail", "/messages", q=" ".join(q for q in query if q) or None, labelIds=ids,
        maxResults=_limit(a.get("limit"), 10, 25),
        includeSpamTrash="true" if ids and ids[0] in ("TRASH", "SPAM") else None)
    rows = await gather([m["id"] for m in found.get("messages") or []], lambda mid: _meta(g, mid))
    return {"messages": [_summary(g, m) for m in rows], "more": bool(found.get("nextPageToken"))}


def _parts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    out, todo = [], [payload]
    while todo and len(out) < 500:
        part = todo.pop(0)
        out.append(part)
        todo = list(part.get("parts") or []) + todo
    return out


def _b64(data: Any) -> bytes:
    raw = str(data or "")
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (binascii.Error, ValueError):
        return b""


def _part_text(part: dict[str, Any]) -> str:
    raw = _b64((part.get("body") or {}).get("data"))
    charset = re.search(r'charset="?([\w.-]+)', _headers({"payload": part}).get("content-type", ""), re.I)
    for enc in ("utf-8", charset.group(1) if charset else "cp1252"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1")


def _body(m: dict[str, Any]) -> str:
    parts = [p for p in _parts(m.get("payload") or {}) if not p.get("filename")]
    plain = [_part_text(p) for p in parts if p.get("mimeType") == "text/plain"]
    if any(t.strip() for t in plain):
        return "\n".join(plain)
    return "\n".join(_html_text(_HIDDEN_HTML.sub("", _part_text(p)))
                     for p in parts if p.get("mimeType") == "text/html")


def _attachments(m: dict[str, Any]) -> list[dict[str, Any]]:
    # Gmail's own attachment ids change on every request; the part id is stable
    return [{"id": p.get("partId"), "name": p["filename"], "size": (p.get("body") or {}).get("size"),
             "content_type": p.get("mimeType")} for p in _parts(m.get("payload") or {}) if p.get("filename")]


async def gmail_read(g: GoogleClient, a: Args) -> dict[str, Any]:
    m = await g.get("gmail", f"/messages/{_id(a.get('id'), 'id')}", format="full")
    h = _headers(m)
    body, truncated = _text(_body(m))
    return {
        "id": m.get("id"), "thread_id": m.get("threadId"), "subject": h.get("subject", ""),
        "from": _person(h.get("from", "")), "to": _people(h.get("to", ""))[:50], "cc": _people(h.get("cc", ""))[:50],
        "received": _millis(m), "labels": m.get("labelIds") or [], "body": body, "truncated": truncated,
        "attachments": _attachments(m), "link": _link(g, m.get("id")),
    }


async def _part_bytes(g: GoogleClient, mid: str, part: dict[str, Any], cap: int) -> bytes:
    body = part.get("body") or {}
    if int(body.get("size") or 0) > cap:
        raise GoogleOpError("attachment above the size limit", 413, "too_large")
    if body.get("attachmentId"):
        body = await g.get("gmail", f"/messages/{mid}/attachments/{_id(body['attachmentId'], 'attachment')}")
    return _b64(body.get("data"))


async def gmail_attachment(g: GoogleClient, a: Args) -> dict[str, Any]:
    mid, wanted = _id(a.get("id"), "id"), str(a.get("attachment_id") or "")
    m = await g.get("gmail", f"/messages/{mid}", format="full")
    part = next((p for p in _parts(m.get("payload") or {}) if p.get("filename") and p.get("partId") == wanted), None)
    if part is None:
        raise GoogleOpError("attachment not found (use an id from action=read)", 404)
    if not part["filename"].lower().endswith(SUPPORTED):
        raise GoogleOpError(f"unsupported file type (supported: {', '.join(SUPPORTED)})")
    data = await _part_bytes(g, mid, part, g.max_bytes)
    return {"name": part["filename"], **await extract(part["filename"], data)}


async def gmail_labels(g: GoogleClient, _a: Args) -> dict[str, Any]:
    rows = (await g.get("gmail", "/labels")).get("labels") or []
    return {"labels": [{"id": x.get("id"), "name": x.get("name"), "type": x.get("type")} for x in rows]}


def _batch(a: Args) -> list[str]:
    ids = a.get("ids")
    if not isinstance(ids, list) or not ids:
        raise GoogleOpError("ids is required (a list of message ids)")
    ids = list(dict.fromkeys(str(i) for i in ids))
    if len(ids) > MAX_BATCH:
        raise GoogleOpError(f"at most {MAX_BATCH} messages per call")
    for i in ids:
        _id(i, "ids")
    return ids


async def gmail_brief(g: GoogleClient, a: Args) -> dict[str, Any]:
    """What the approval card shows about the target messages (internal, not a tool action)."""

    async def one(mid: str) -> dict[str, Any]:
        try:
            m = await _meta(g, mid)
        except GoogleOpError as exc:
            if exc.status == 404:
                return {"id": mid, "found": False}
            raise
        h = _headers(m)
        return {"id": mid, "found": True, "subject": h.get("subject", ""), "from": _person(h.get("from", ""))}

    return {"messages": await gather(_batch(a), one)}


def _subject(value: Any) -> str:
    text = str(value or "")
    if "\r" in text or "\n" in text:  # would inject headers
        raise GoogleOpError("subject must be a single line")
    return text[:500]


def _mime(a: Args, *, to: list[str], cc: list[str], bcc: list[str], subject: str) -> EmailMessage:
    if len(to) + len(cc) + len(bcc) > MAX_RECIPIENTS:
        raise GoogleOpError(f"at most {MAX_RECIPIENTS} recipients")
    body = str(a.get("body") or "")
    if len(body) > 200_000:
        raise GoogleOpError("body too large")
    is_html = bool(a.get("html"))
    if is_markdown(a, GoogleOpError):
        body, is_html = to_html(body), True
    msg = EmailMessage(policy=SMTP)
    for name, addrs in (("To", to), ("Cc", cc), ("Bcc", bcc)):
        if addrs:
            msg[name] = ", ".join(addrs)
    msg["Subject"] = _subject(subject)
    msg.set_content(body, subtype="html" if is_html else "plain")
    return msg


def _raw(msg: EmailMessage) -> str:
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def _addressed(a: Args) -> EmailMessage:
    to, cc, bcc = (_emails(a.get(k), k) for k in ("to", "cc", "bcc"))
    return _mime(a, to=to, cc=cc, bcc=bcc, subject=a.get("subject") or "")


async def gmail_draft(g: GoogleClient, a: Args) -> dict[str, Any]:
    d = await g.call("POST", "gmail", "/drafts", json={"message": {"raw": _raw(_addressed(a))}})
    return {"draft_id": d.get("id"), "saved_in": "Drafts (not sent)"}


async def gmail_reply_info(g: GoogleClient, a: Args) -> dict[str, Any]:
    """Who a reply goes to. Also what the approval card shows, so card and send always agree."""
    m = await _meta(g, a.get("id"), "Subject", "From", "Reply-To", "To", "Cc", "Message-ID", "References")
    h, me = _headers(m), g.email.casefold()

    def emails(*names: str) -> list[str]:
        found = [p["email"] for n in names for p in _people(h.get(n, ""))]
        return [e for e in dict.fromkeys(found) if e.casefold() != me]

    mine = _person(h.get("from", ""))["email"].casefold() == me
    to = emails("to") if mine else (emails("reply-to") or emails("from"))
    others = emails("cc") if mine else emails("to", "cc")
    cc = [e for e in others if e not in to] if a.get("reply_all") else []
    subject = h.get("subject", "")
    return {
        "to": to, "cc": cc, "thread_id": m.get("threadId"), "message_id": h.get("message-id", ""),
        "references": h.get("references", ""),
        "subject": subject if subject.casefold().startswith("re:") else f"Re: {subject}",
    }


async def gmail_send(g: GoogleClient, a: Args) -> dict[str, Any]:
    if not a.get("reply_to_id"):
        msg = _addressed(a)
        if not msg["To"]:
            raise GoogleOpError("to is required")
        m = await g.call("POST", "gmail", "/messages/send", json={"raw": _raw(msg)})
        return {"sent": True, "id": m.get("id")}
    info = await gmail_reply_info(g, {"id": a["reply_to_id"], "reply_all": a.get("reply_all")})
    if not info["to"]:
        raise GoogleOpError("the original message has nobody to reply to")
    subject = " ".join(info["subject"].split())
    msg = _mime(a, to=_emails(info["to"], "to"), cc=_emails(info["cc"], "cc"), bcc=[], subject=subject)
    if info["message_id"]:  # without these headers Gmail does not keep the reply in the thread
        refs = f"{info['references']} {info['message_id']}".split()
        msg["In-Reply-To"] = refs[-1]
        msg["References"] = " ".join(refs[-20:])
    m = await g.call("POST", "gmail", "/messages/send", json={"raw": _raw(msg), "threadId": info["thread_id"]})
    return {"sent": True, "id": m.get("id"), "to": info["to"], "cc": info["cc"]}


async def gmail_forward(g: GoogleClient, a: Args) -> dict[str, Any]:
    to = _emails(a.get("to"), "to")
    if not to:
        raise GoogleOpError("to is required")
    mid = _id(a.get("id"), "id")
    m = await g.get("gmail", f"/messages/{mid}", format="full")
    h = _headers(m)
    head = "\n".join(f"{k}: {h.get(k.lower(), '')}" for k in ("From", "Date", "Subject", "To"))
    text = f"{a.get('body') or ''}\n\n---------- Forwarded message ---------\n{head}\n\n{_body(m)}"
    subject = " ".join(h.get("subject", "").split())
    subject = subject if subject.casefold().startswith("fwd:") else f"Fwd: {subject}"
    content: Args = {"body": text[:200_000]}
    if is_markdown(a, GoogleOpError):
        # only OUR comment is Markdown; the original message stays literal text
        quoted = f"---------- Forwarded message ---------\n{head}\n\n{_body(m)}"[:100_000]
        content = {"html": True, "body": to_html(str(a.get("body") or "")[:50_000]) + "<br>"
                   + html.escape(quoted).replace("\n", "<br>")}
    msg = _mime(content, to=to, cc=[], bcc=[], subject=subject)
    total = 0
    for part in _parts(m.get("payload") or {}):
        if not part.get("filename"):
            continue
        data = await _part_bytes(g, mid, part, 20 * 1_048_576)
        total += len(data)
        if total > 20 * 1_048_576:
            raise GoogleOpError("the attachments are too large to forward", 413, "too_large")
        kind = str(part.get("mimeType") or "").partition("/")
        ok = kind[0] in ("application", "audio", "image", "video", "text") and kind[2]
        main, sub = (kind[0], kind[2]) if ok else ("application", "octet-stream")
        msg.add_attachment(data, maintype=main, subtype=sub, filename=" ".join(part["filename"].split()))
    sent = await g.call("POST", "gmail", "/messages/send", json={"raw": _raw(msg)})
    return {"sent": True, "id": sent.get("id"), "forwarded_to": to}


async def _modify(g: GoogleClient, a: Args, add: list[str], remove: list[str]) -> dict[str, Any]:
    ids = _batch(a)
    await g.call("POST", "gmail", "/messages/batchModify",
                 json={"ids": ids, "addLabelIds": add, "removeLabelIds": remove})
    return {"changed": len(ids)}


async def gmail_mark_read(g: GoogleClient, a: Args) -> dict[str, Any]:
    read = a.get("read") is not False
    return await _modify(g, a, [] if read else ["UNREAD"], ["UNREAD"] if read else [])


async def gmail_archive(g: GoogleClient, a: Args) -> dict[str, Any]:
    return await _modify(g, a, [], ["INBOX"])


async def gmail_label(g: GoogleClient, a: Args) -> dict[str, Any]:
    lists = []
    for key in ("add", "remove"):
        value = a.get(key) or []
        names = [str(x).strip() for x in (value if isinstance(value, list) else [value]) if str(x).strip()]
        lists.append(await _label_ids(g, names, assignable=True) if names else [])
    if not any(lists):
        raise GoogleOpError("add or remove is required (label names)")
    return await _modify(g, a, *lists)


async def gmail_trash(g: GoogleClient, a: Args) -> dict[str, Any]:
    async def one(mid: str) -> str | None:
        try:
            await g.call("POST", "gmail", f"/messages/{_id(mid, 'id')}/trash")
        except GoogleOpError:
            return mid
        return None

    ids = _batch(a)
    failed = [x for x in await gather(ids, one) if x]
    if len(failed) == len(ids):
        raise GoogleOpError("none of the messages could be moved to the trash", 502)
    return {"trashed": len(ids) - len(failed), "failed": failed}


# --- Calendar -----------------------------------------------------------------------


def zone(name: Any) -> ZoneInfo:
    try:
        return ZoneInfo(str(name or "UTC").strip() or "UTC")
    except Exception as exc:  # noqa: BLE001 — unknown name, bad path: all the caller's mistake
        raise GoogleOpError("timezone must be an IANA name such as America/Sao_Paulo") from exc


def when(value: Any, tz: Any) -> dt.datetime:
    """ISO 8601 -> aware datetime (no offset = in ``tz``); Google requires the offset."""
    try:
        at = dt.datetime.fromisoformat(str(value or "").strip())
    except ValueError as exc:
        raise GoogleOpError("dates must be ISO 8601, e.g. 2026-01-31T09:00") from exc
    return at if at.tzinfo else at.replace(tzinfo=zone(tz))


def _cal(a: Args) -> str:
    # holiday and birthday calendars have a '#' in the id
    parts = str(a.get("calendar_id") or "primary").strip().split("#")
    return f"/calendars/{'%23'.join(_id(p, 'calendar_id') for p in parts)}/events"


def _last_day(end: Any) -> str | None:
    """Google's all-day end is the day AFTER the last one; here ``end`` is the last day."""
    return (dt.date.fromisoformat(str(end)) - dt.timedelta(days=1)).isoformat() if end else None


def _event(e: dict[str, Any]) -> dict[str, Any]:
    start, end = e.get("start") or {}, e.get("end") or {}
    org = e.get("organizer") or {}
    return {
        "id": e.get("id"), "subject": e.get("summary") or "", "start": start.get("dateTime") or start.get("date"),
        "end": end.get("dateTime") or _last_day(end.get("date")), "timezone": start.get("timeZone"),
        "all_day": "date" in start, "cancelled": e.get("status") == "cancelled",
        "location": e.get("location"), "organizer": {"name": org.get("displayName", ""), "email": org.get("email", "")},
        "attendees": [{"name": x.get("displayName", ""), "email": x.get("email", ""), "response": x.get("responseStatus")}
                      for x in e.get("attendees") or []][:30],
        "preview": _html_text(e.get("description"))[:500], "link": e.get("htmlLink"),
        "join_url": e.get("hangoutLink"), "recurring": bool(e.get("recurringEventId")),
    }


async def gcal_calendars(g: GoogleClient, _a: Args) -> dict[str, Any]:
    rows = (await g.get("calendar", "/users/me/calendarList", maxResults=100)).get("items") or []
    return {"calendars": [{"id": c.get("id"), "name": c.get("summaryOverride") or c.get("summary"),
                           "primary": bool(c.get("primary")), "access": c.get("accessRole"),
                           "timezone": c.get("timeZone")} for c in rows]}


async def gcal_list(g: GoogleClient, a: Args) -> dict[str, Any]:
    if not a.get("start") or not a.get("end"):
        raise GoogleOpError("start and end (ISO 8601) are required")
    tz = a.get("timezone") or "UTC"
    data = await g.get(
        "calendar", _cal(a), timeMin=when(a["start"], tz).isoformat(), timeMax=when(a["end"], tz).isoformat(),
        singleEvents="true", orderBy="startTime", timeZone=str(tz), maxResults=_limit(a.get("limit"), 25, 100),
        q=str(a.get("query") or "").strip() or None)
    return {"events": [_event(e) for e in data.get("items") or []], "more": bool(data.get("nextPageToken"))}


async def gcal_get(g: GoogleClient, a: Args) -> dict[str, Any]:
    e = await g.get("calendar", f"{_cal(a)}/{_id(a.get('id'), 'id')}", timeZone=a.get("timezone"))
    body, truncated = _text(_html_text(e.get("description")))
    return {"event": {**_event(e), "body": body, "truncated": truncated}}


async def gcal_free_busy(g: GoogleClient, a: Args) -> dict[str, Any]:
    people = _emails(a.get("people"), "people") or [g.email]
    if len(people) > 20:
        raise GoogleOpError("at most 20 people")
    tz = a.get("timezone") or "UTC"
    data = await g.call("POST", "calendar", "/freeBusy", json={
        "timeMin": when(a.get("start"), tz).isoformat(), "timeMax": when(a.get("end"), tz).isoformat(),
        "timeZone": str(tz), "items": [{"id": p} for p in people]})
    cals = data.get("calendars") or {}
    return {"people": [{"email": p, "busy": (cals.get(p) or {}).get("busy") or [],
                        "visible": p in cals and not (cals[p] or {}).get("errors")} for p in people]}


def _event_body(a: Args, *, creating: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "subject" in a:
        out["summary"] = str(a["subject"] or "")[:500]
    if a.get("start") or a.get("end"):
        if not (a.get("start") and a.get("end")):
            raise GoogleOpError("start and end must be given together")
        tz = str(a.get("timezone") or "UTC")
        start, end = when(a["start"], tz), when(a["end"], tz)
        if a.get("all_day"):
            if end.date() < start.date():
                raise GoogleOpError("end must not be before start")
            after = end.date() + dt.timedelta(days=1)  # see _last_day
            out["start"], out["end"] = ({"date": d.isoformat()} for d in (start.date(), after))
        else:
            if end <= start:
                raise GoogleOpError("end must be after start")
            out["start"], out["end"] = ({"dateTime": t.isoformat(), "timeZone": tz} for t in (start, end))
        if not creating:  # PATCH merges: drop the other form, or all-day <-> timed is refused
            unset = {"dateTime": None, "timeZone": None} if a.get("all_day") else {"date": None}
            out["start"], out["end"] = out["start"] | unset, out["end"] | unset
    if creating and not (out.get("summary") and out.get("start")):
        raise GoogleOpError("subject, start and end are required")
    if "location" in a:
        out["location"] = str(a["location"] or "")[:500]
    markdown = is_markdown(a, GoogleOpError)
    if "body" in a:
        text = str(a["body"] or "")[:8000]
        out["description"] = to_html(text) if markdown else text
    if "attendees" in a:
        att = _emails(a["attendees"], "attendees")
        if len(att) > MAX_RECIPIENTS:
            raise GoogleOpError(f"at most {MAX_RECIPIENTS} attendees")
        out["attendees"] = [{"email": e} for e in att]
    if a.get("online_meeting"):
        out["conferenceData"] = {"createRequest": {
            "requestId": uuid.uuid4().hex, "conferenceSolutionKey": {"type": "hangoutsMeet"}}}
    if not out:
        raise GoogleOpError("nothing to change")
    return out


# Attendees are always notified: that is what the approval card tells the user.
_NOTIFY = {"sendUpdates": "all", "conferenceDataVersion": 1}


async def gcal_create(g: GoogleClient, a: Args) -> dict[str, Any]:
    e = await g.call("POST", "calendar", _cal(a), params=_NOTIFY, json=_event_body(a, creating=True))
    return {"event_id": e.get("id"), "link": e.get("htmlLink"), "join_url": e.get("hangoutLink")}


async def gcal_update(g: GoogleClient, a: Args) -> dict[str, Any]:
    body = _event_body(a, creating=False)
    path = f"{_cal(a)}/{_id(a.get('id'), 'id')}"
    now = await g.get("calendar", path) if {"attendees", "conferenceData"} & set(body) else {}
    if now.get("hangoutLink"):  # it already has a Meet link: never replace it
        body.pop("conferenceData", None)
    if "attendees" in body:  # keep the answers of the people who stay invited
        known = {str(x.get("email")).casefold(): x for x in now.get("attendees") or []}
        body["attendees"] = [known.get(x["email"].casefold(), x) for x in body["attendees"]]
    e = await g.call("PATCH", "calendar", path, params=_NOTIFY, json=body)
    return {"event_id": e.get("id") or a.get("id"), "updated": sorted(body)}


async def gcal_delete(g: GoogleClient, a: Args) -> dict[str, Any]:
    await g.call("DELETE", "calendar", f"{_cal(a)}/{_id(a.get('id'), 'id')}", params={"sendUpdates": "all"})
    return {"deleted": True}


async def gcal_respond(g: GoogleClient, a: Args) -> dict[str, Any]:
    answer = {"accept": "accepted", "decline": "declined", "tentative": "tentative"}.get(str(a.get("response")))
    if not answer:
        raise GoogleOpError("response must be accept, decline or tentative")
    path = f"{_cal(a)}/{_id(a.get('id'), 'id')}"
    people = (await g.get("calendar", path)).get("attendees") or []
    me = next((x for x in people if x.get("self")), None)
    if me is None:
        raise GoogleOpError("this account is not invited to that event")
    me["responseStatus"] = answer
    if a.get("comment"):
        me["comment"] = str(a["comment"])[:1000]
    await g.call("PATCH", "calendar", path, params={"sendUpdates": "all"}, json={"attendees": people})
    return {"response": answer}


_MAIL_R = (f"{_G}gmail.readonly", f"{_G}gmail.modify")
_MAIL_W = (f"{_G}gmail.modify",)
_CAL_R = (f"{_G}calendar.readonly",)
_CAL_W = (f"{_G}calendar.events",)

OPS: dict[str, Op] = {
    **{f.__name__: Op(f, _MAIL_R) for f in (
        gmail_search, gmail_read, gmail_attachment, gmail_labels, gmail_brief, gmail_reply_info)},
    **{f.__name__: Op(f, _MAIL_W, write=True) for f in (
        gmail_draft, gmail_send, gmail_forward, gmail_mark_read, gmail_archive, gmail_label, gmail_trash)},
    **{f.__name__: Op(f, _CAL_R) for f in (gcal_calendars, gcal_list, gcal_get, gcal_free_busy)},
    **{f.__name__: Op(f, _CAL_W, write=True) for f in (gcal_create, gcal_update, gcal_delete, gcal_respond)},
}
