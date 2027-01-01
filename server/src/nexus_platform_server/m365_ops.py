# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 operations as the signed-in user (Graph delegated): mail, calendar,
SharePoint. ``READ_OPS`` are read-only; ``WRITE_OPS`` change data (each one needs the admin's
``allow_write`` and the matching scope in the user's grant — enforced by the route — and
the human's approval, asked by the worker before it calls).

Every result is shaped for an LLM: small ``$select``, plain-text bodies, truncated.
Graph error bodies are never forwarded (only the HTTP status → a stable message).
Authorization is Graph's own: the user's token can only reach what the user can.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

from .graph import GraphClient, GraphError, failure_info, is_personal_site, site_ref_from_link
from .kb_extractors import SUPPORTED, ExtractError, extract_markdown
from .rich_text import is_markdown, to_html

log = logging.getLogger(__name__)

MAX_TEXT_CHARS = 24_000
_MAIL_SELECT = "id,subject,from,receivedDateTime,bodyPreview,isRead,hasAttachments,webLink,conversationId,parentFolderId"
_EVENT_SELECT = ("id,subject,start,end,location,organizer,attendees,isAllDay,isCancelled,webLink,bodyPreview,"
                 "isOnlineMeeting,onlineMeeting")
_ID_RE = re.compile(r"^[A-Za-z0-9_\-=+/.!,:$@ ]{1,2048}$")


class OpError(Exception):
    """``graph_code``/``request_id`` identify the Graph failure behind it (for logs and support)."""

    def __init__(self, message: str, status: int = 400, graph_code: str = "", request_id: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.graph_code = graph_code
        self.request_id = request_id


def _id(value: Any, field: str) -> str:
    v = str(value or "").strip()
    if not v or not _ID_RE.match(v):
        raise OpError(f"{field} is required or invalid")
    return quote(v, safe="")  # an id can never add path segments/query


def _limit(value: Any, default: int, hi: int) -> int:
    try:
        return max(1, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _odata_str(value: str) -> str:
    return value.replace("'", "''")


def _text(value: Any, cap: int = MAX_TEXT_CHARS) -> tuple[str, bool]:
    s = str(value or "")
    return (s[:cap], True) if len(s) > cap else (s, False)


async def _get(graph: GraphClient, url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    resp = await graph.request("GET", url, headers=headers, retry_429=True)
    _check(resp.status_code, resp)
    data = resp.json()
    return data if isinstance(data, dict) else {}


def _check(status: int, resp: Any = None) -> None:
    if status in (200, 201, 202, 204):
        return
    msg = {
        400: "Graph rejected the request (check the arguments)",
        401: "Microsoft 365 session invalid; reconnect",
        403: "not allowed by Microsoft 365 (missing consent/permission)",
        404: "not found (or no access)",
        409: "already exists (nothing was changed)",
        429: "Microsoft 365 is throttling; try again shortly",
    }.get(status, f"Microsoft 365 error (HTTP {status})")
    code, request_id = failure_info(resp) if resp is not None else ("", "")
    raise OpError(msg, 502 if status >= 500 else status, code, request_id)


def _addr(entry: Any) -> dict[str, str]:
    ea = (entry or {}).get("emailAddress") or {}
    return {"name": str(ea.get("name") or ""), "email": str(ea.get("address") or "")}


# --- mail ----------------------------------------------------------------------

# A shared mailbox address becomes a path segment: no / ? # % (nor spaces or quotes).
_MAILBOX_RE = re.compile(r"^[A-Za-z0-9._+\-]{1,64}@[A-Za-z0-9\-]{1,63}(\.[A-Za-z0-9\-]{1,63})+$")


def mailbox_of(a: dict[str, Any]) -> str:
    """The shared mailbox a mail call targets, lower-cased; "" = the user's own."""
    raw = a.get("mailbox")
    if raw is None or raw == "":
        return ""
    box = str(raw).strip()
    if not isinstance(raw, str) or not _MAILBOX_RE.fullmatch(box):
        raise OpError("mailbox must be the e-mail address of a shared mailbox")
    return box.lower()


def _box(a: dict[str, Any]) -> str:
    box = mailbox_of(a)
    return f"/users/{quote(box, safe='@')}" if box else "/me"


_WELL_KNOWN_FOLDERS = {
    "inbox": "inbox", "sent": "sentitems", "sentitems": "sentitems", "drafts": "drafts",
    "trash": "deleteditems", "deleted": "deleteditems", "deleteditems": "deleteditems",
    "archive": "archive", "junk": "junkemail", "junkemail": "junkemail", "spam": "junkemail",
    "outbox": "outbox",
}


def _folder_messages_path(folder: Any, box: str = "/me") -> str:
    """`folder` = well-known name (inbox, sent, drafts, trash, archive, junk, outbox) or the id
    of any folder returned by `mail_folders`. Empty = every folder."""
    raw = str(folder or "").strip()
    if not raw:
        return f"{box}/messages"
    well_known = _WELL_KNOWN_FOLDERS.get(raw.lower())
    return f"{box}/mailFolders/{well_known or _id(raw, 'folder')}/messages"


_FOLDER_DEPTH = 10  # ancestors followed to build a path
_FOLDER_LOOKUPS = 80  # folder GETs spent on paths per call
_FOLDER_SECONDS = 12.0  # time spent on them: the worker gives the whole call 45 s


class _FolderPaths:
    """Full paths ("Clientes/Acme/Order 1") of mail folders, walking up `parentFolderId`.

    Best effort: a path that cannot be built completely is None, never a partial one."""

    def __init__(self, graph: GraphClient, box: str) -> None:
        self.graph, self.box = graph, box
        self.known: dict[str, tuple[str, str] | None] = {}  # id -> (name, parent id)
        self.root: str | None = None  # the hidden mailbox root is not part of any path
        self.lookups = 0
        self.deadline = time.monotonic() + _FOLDER_SECONDS

    async def _fetch(self, ref: str) -> dict[str, Any] | None:
        left = self.deadline - time.monotonic()
        if self.lookups >= _FOLDER_LOOKUPS or left <= 0:
            return None
        self.lookups += 1
        try:
            url = f"{self.box}/mailFolders/{ref}?$select=id,displayName,parentFolderId"
            resp = await asyncio.wait_for(self.graph.request("GET", url), left)  # throttling waits count
            data = resp.json() if resp.status_code == 200 else None
        except (GraphError, ValueError, TimeoutError):
            return None
        return data if isinstance(data, dict) else None

    def add(self, folder: dict[str, Any]) -> None:
        if folder.get("id"):
            self.known[str(folder["id"])] = (str(folder.get("displayName") or ""),
                                             str(folder.get("parentFolderId") or ""))

    async def path(self, folder_id: Any) -> str | None:
        if self.root is None:
            self.root = str((await self._fetch("msgfolderroot") or {}).get("id") or "")
        names: list[str] = []
        ref = str(folder_id or "")
        for _ in range(_FOLDER_DEPTH + 1):  # the extra step reaches the root
            if not ref or (self.root and ref == self.root):
                break
            if ref not in self.known:
                if not _ID_RE.match(ref):
                    return None
                found = await self._fetch(quote(ref, safe=""))
                if found is None:
                    return None
                self.known[ref] = (str(found.get("displayName") or ""), str(found.get("parentFolderId") or ""))
            name, ref = self.known[ref]  # type: ignore[misc]
            names.append(name)
        else:
            return None
        return "/".join(reversed(names)) if names else None


async def _folder_of(paths: _FolderPaths, m: dict[str, Any]) -> dict[str, Any] | None:
    fid = m.get("parentFolderId")
    return {"id": fid, "path": await paths.path(fid)} if fid else None


async def mail_search(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    top = _limit(a.get("limit"), 10, 25)
    base = _folder_messages_path(a.get("folder"), _box(a))
    q = f"$select={_MAIL_SELECT}&$top={top}"
    query = str(a.get("query") or "").strip()
    headers = None
    if query:
        # $search cannot be combined with $orderby/$filter in Graph
        q += f'&$search="{quote(query.replace(chr(34), " "), safe="")}"'
        headers = {"ConsistencyLevel": "eventual"}
    else:
        q += "&$orderby=receivedDateTime desc"
        filters = []
        if a.get("since"):
            filters.append(f"receivedDateTime ge {_odata_str(str(a['since']))}")
        if a.get("unread_only"):
            filters.append("isRead eq false")
        if filters:
            q += "&$filter=" + quote(" and ".join(filters), safe="")
    data = await _get(graph, f"{base}?{q.replace(' ', '%20')}", headers)
    paths = _FolderPaths(graph, _box(a))
    return {"messages": [
        {
            "id": m.get("id"), "subject": m.get("subject"), "from": _addr(m.get("from")),
            "received": m.get("receivedDateTime"), "preview": _text(m.get("bodyPreview"), 300)[0],
            "unread": m.get("isRead") is False, "has_attachments": bool(m.get("hasAttachments")),
            "link": m.get("webLink"), "folder": await _folder_of(paths, m),
        } for m in data.get("value", [])
    ]}


async def mail_read(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    mid = _id(a.get("id"), "id")
    m = await _get(
        graph,
        f"{_box(a)}/messages/{mid}?$select=id,subject,from,toRecipients,ccRecipients,receivedDateTime,"
        "body,hasAttachments,webLink,conversationId,parentFolderId",
        {"Prefer": 'outlook.body-content-type="text"'},
    )
    body, truncated = _text((m.get("body") or {}).get("content"))
    atts: list[dict[str, Any]] = []
    if m.get("hasAttachments"):
        att = await _get(graph, f"{_box(a)}/messages/{mid}/attachments?$select=id,name,size,contentType&$top=50")
        atts = [{"id": x.get("id"), "name": x.get("name"), "size": x.get("size"),
                 "content_type": x.get("contentType")} for x in att.get("value", [])]
    return {
        "id": m.get("id"), "subject": m.get("subject"), "from": _addr(m.get("from")),
        "to": [_addr(r) for r in m.get("toRecipients", [])],
        "cc": [_addr(r) for r in m.get("ccRecipients", [])],
        "received": m.get("receivedDateTime"), "body": body, "truncated": truncated,
        "attachments": atts, "link": m.get("webLink"), "folder": await _folder_of(_FolderPaths(graph, _box(a)), m),
    }


# --- calendar --------------------------------------------------------------------


def _event(e: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": e.get("id"), "subject": e.get("subject"),
        "start": (e.get("start") or {}).get("dateTime"), "end": (e.get("end") or {}).get("dateTime"),
        "timezone": (e.get("start") or {}).get("timeZone"), "all_day": bool(e.get("isAllDay")),
        "cancelled": bool(e.get("isCancelled")),
        "location": (e.get("location") or {}).get("displayName"),
        "organizer": _addr(e.get("organizer")),
        "attendees": [{**_addr(x), "response": ((x.get("status") or {}).get("response"))}
                      for x in e.get("attendees", [])][:30],
        "preview": _text(e.get("bodyPreview"), 500)[0], "link": e.get("webLink"),
        "online": bool(e.get("isOnlineMeeting")), "join_url": (e.get("onlineMeeting") or {}).get("joinUrl"),
    }


async def cal_list(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    start, end = str(a.get("start") or "").strip(), str(a.get("end") or "").strip()
    if not start or not end:
        raise OpError("start and end (ISO 8601) are required")
    tz = str(a.get("timezone") or "UTC").strip()
    top = _limit(a.get("limit"), 25, 100)
    url = (f"/me/calendarView?startDateTime={quote(start, safe='')}&endDateTime={quote(end, safe='')}"
           f"&$select={_EVENT_SELECT}&$orderby=start/dateTime&$top={top}")
    data = await _get(graph, url, {"Prefer": f'outlook.timezone="{tz.replace(chr(34), "")}"'})
    return {"events": [_event(e) for e in data.get("value", [])]}


async def cal_get(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    tz = str(a.get("timezone") or "UTC").strip()
    e = await _get(graph, f"/me/events/{_id(a.get('id'), 'id')}?$select={_EVENT_SELECT},body",
                   {"Prefer": f'outlook.timezone="{tz.replace(chr(34), "")}", outlook.body-content-type="text"'})
    out = _event(e)
    out["body"], out["truncated"] = _text((e.get("body") or {}).get("content"))
    return {"event": out}


# --- SharePoint / OneDrive ---------------------------------------------------------


def _drive_path(a: dict[str, Any]) -> str:
    """`drive_id` = a drive id, or "me" for the user's personal OneDrive."""
    raw = str(a.get("drive_id") or "").strip()
    return "/me/drive" if raw.lower() == "me" else f"/drives/{_id(raw, 'drive_id')}"


def _item(it: dict[str, Any]) -> dict[str, Any]:
    ref = it.get("parentReference") or {}
    return {
        "name": it.get("name"), "item_id": it.get("id"), "drive_id": ref.get("driveId"),
        "site_id": ref.get("siteId"), "size": it.get("size"), "folder": "folder" in it,
        "modified": it.get("lastModifiedDateTime"), "link": it.get("webUrl"),
    }


async def _search_hits(graph: GraphClient, entity: str, query: str, size: int) -> list[dict[str, Any]]:
    body = {"requests": [{"entityTypes": [entity], "query": {"queryString": query}, "from": 0, "size": size}]}
    resp = await graph.request("POST", "/search/query", json=body, retry_429=True)
    _check(resp.status_code, resp)
    return [hit for item in (resp.json() or {}).get("value", [])
            for cont in item.get("hitsContainers", []) for hit in cont.get("hits", []) if hit.get("resource")]


async def sp_search(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    query = str(a.get("query") or "").strip()
    if not query:
        raise OpError("query is required")
    hits = await _search_hits(graph, "driveItem", query[:300], _limit(a.get("limit"), 10, 25))
    return {"results": [{**_item(h["resource"]), "summary": _text(h.get("summary"), 300)[0]} for h in hits]}


SITES_MAX = 50
_SITE_SOURCE_TIMEOUT_S = 20.0


async def _find_sites(graph: GraphClient, text: str) -> list[dict[str, Any]]:
    """Sites the user can open: by name, by pasted link, or (no text) the ones they follow plus
    what Microsoft Search returns. Graph's site endpoints fail on their own now and then, so each
    source is independent: this only fails when all of them do."""
    await graph._ensure_token()  # outside the timeouts: cancelling a refresh would lose the rotated token

    async def by_name() -> list[dict[str, Any]]:
        return (await _get(graph, f"/sites?search={quote(text, safe='')}")).get("value", [])

    async def followed() -> list[dict[str, Any]]:
        return (await _get(graph, "/me/followedSites")).get("value", [])

    async def by_search() -> list[dict[str, Any]]:
        hits = await _search_hits(graph, "site", text[:300] or "contentclass:STS_Site", SITES_MAX)
        return [{**h["resource"], "id": h["resource"].get("id") or h.get("hitId")} for h in hits]

    if ref := site_ref_from_link(text):
        found = [await _get(graph, f"/sites/{ref}")]
    else:
        found, errors, answered = [], [], False
        for name, source in (("search", by_name) if text else ("followed", followed), ("query", by_search)):
            if text and found:
                break  # the second source is the fallback of a search, a complement of the opening list
            try:
                found += await asyncio.wait_for(source(), _SITE_SOURCE_TIMEOUT_S)
                answered = True
            except (OpError, GraphError, TimeoutError) as exc:
                errors.append(exc)
                log.info("m365: site source %s failed: status=%s code=%s request-id=%s (%s)", name,
                         getattr(exc, "status", 0), getattr(exc, "graph_code", "") or "-",
                         getattr(exc, "request_id", "") or "-", type(exc).__name__)
        if not answered:
            first = errors[0]
            raise OpError("Microsoft 365 took too long to answer", 502) if isinstance(first, TimeoutError) else first
    sites: dict[str, dict[str, Any]] = {}
    for s in found:
        if s.get("id") and not is_personal_site(s):
            sites.setdefault(str(s["id"]), {
                "site_id": s["id"], "name": s.get("displayName") or s.get("name"), "link": s.get("webUrl")})
    return list(sites.values())[:SITES_MAX]


async def sp_list(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    top = _limit(a.get("limit"), 50, 200)
    if a.get("drive_id"):
        where = f"/items/{_id(a['item_id'], 'item_id')}" if a.get("item_id") else "/root"
        data = await _get(graph, f"{_drive_path(a)}{where}/children?$top={top}")
        return {"items": [_item(i) for i in data.get("value", [])]}
    if a.get("site_id"):
        url, drives = f"/sites/{_id(a['site_id'], 'site_id')}/drives?$select=id,name,webUrl", []
        for _ in range(BROWSE_MAX_PAGES):
            data = await _get(graph, url)
            drives += data.get("value", [])
            url = str(data.get("@odata.nextLink") or "")
            if not url:
                break
        return {"drives": [{"drive_id": d.get("id"), "name": d.get("name"), "link": d.get("webUrl")}
                           for d in drives]}
    q = str(a.get("site_search") or "").strip()
    if not q:
        raise OpError("give drive_id (+item_id), site_id or site_search")
    return {"sites": (await _find_sites(graph, q))[:top]}


BROWSE_MAX_PAGES = 10


async def sp_browse(graph: GraphClient, what: str, a: dict[str, Any]) -> dict[str, Any]:
    """Library/folder picker of the web UI: names and ids only, never file names or content."""
    if what == "sites":
        return {"sites": await _find_sites(graph, str(a.get("q") or "").strip()[:200])}
    if what == "drives":
        _id(a.get("site_id"), "site_id")
        return await sp_list(graph, {"site_id": a["site_id"]})
    drive = _drive_path(a)
    if what == "drive":
        d = await _get(graph, f"{drive}?$select=id,name,webUrl")
        return {"name": d.get("name"), "link": d.get("webUrl")}
    where = f"/items/{_id(a['item_id'], 'item_id')}" if a.get("item_id") else "/root"
    url, folders = f"{drive}{where}/children?$select=id,name,folder&$top=200", []
    for _ in range(BROWSE_MAX_PAGES):  # Graph has no folder-only filter here
        data = await _get(graph, url)
        folders += [{"item_id": i.get("id"), "name": i.get("name")} for i in data.get("value", []) if "folder" in i]
        url = str(data.get("@odata.nextLink") or "")
        if not url:
            break
    return {"folders": folders, "truncated": bool(url)}


async def sp_read(graph: GraphClient, a: dict[str, Any], max_bytes: int) -> dict[str, Any]:
    drive, item = _drive_path(a), _id(a.get("item_id"), "item_id")
    meta = await _get(graph, f"{drive}/items/{item}?$select=id,name,size,webUrl,file,folder")
    name = str(meta.get("name") or "")
    if "folder" in meta:
        raise OpError("that item is a folder; use sp_list")
    if not name.lower().endswith(SUPPORTED):
        raise OpError(f"unsupported file type (supported: {', '.join(SUPPORTED)})")
    if int(meta.get("size") or 0) > max_bytes:
        raise OpError("file above the size limit", 413)
    try:
        data = await graph.download(f"{drive}/items/{item}/content", max_bytes)
        text = extract_markdown(name, data)
    except GraphError as exc:
        _check(exc.status or 502)
        raise OpError(str(exc), 502) from exc
    except ExtractError as exc:
        raise OpError(f"could not extract text: {exc}", 422) from exc
    content, truncated = _text(text)
    return {"name": name, "content": content, "truncated": truncated, "link": meta.get("webUrl")}


_MAX_FOLDERS = 400  # folders returned by one listing
_MAX_CHILD_LISTINGS = 50  # top-level folders expanded by one listing
_FOLDER_SELECT = "$select=id,displayName,parentFolderId,totalItemCount,unreadItemCount,childFolderCount&$top=100"


async def _folder_pages(graph: GraphClient, url: str, room: int) -> tuple[list[dict[str, Any]], bool]:
    """Every folder of a listing (following nextLink) up to `room`; True = some were left out."""
    found: list[dict[str, Any]] = []
    while url:
        data = await _get(graph, url)
        found += data.get("value", [])
        url = str(data.get("@odata.nextLink") or "")
        if len(found) >= room:
            return found[:room], bool(url) or len(found) > room
    return found, False


def _folder(f: dict[str, Any], above: str | None, parent: str | None) -> dict[str, Any]:
    name = str(f.get("displayName") or "")
    return {"id": f.get("id"), "name": name, "parent": parent, "parent_id": f.get("parentFolderId"),
            "path": None if above is None else f"{above}/{name}" if above else name,
            "total": f.get("totalItemCount"), "unread": f.get("unreadItemCount"),
            "has_children": (f.get("childFolderCount") or 0) > 0}


async def mail_folders(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    """Without `parent`: top-level folders and their direct children. With it: the direct
    children of that folder, at any depth."""
    box = _box(a)
    parent = str(a.get("parent") or "").strip()
    if parent:
        ref = _WELL_KNOWN_FOLDERS.get(parent.lower()) or _id(parent, "parent")
        me = await _get(graph, f"{box}/mailFolders/{ref}?$select=id,displayName,parentFolderId")
        paths = _FolderPaths(graph, box)
        paths.add(me)
        above = await paths.path(me.get("id"))
        kids, cut = await _folder_pages(graph, f"{box}/mailFolders/{ref}/childFolders?{_FOLDER_SELECT}", _MAX_FOLDERS)
        return {"folder": {"id": me.get("id"), "name": me.get("displayName"), "path": above},
                "folders": [_folder(k, above, me.get("displayName")) for k in kids], "truncated": cut}
    top, cut = await _folder_pages(graph, f"{box}/mailFolders?{_FOLDER_SELECT}", _MAX_FOLDERS)
    out = [_folder(f, "", None) for f in top]
    listed = 0
    for f in top:
        if not (f.get("childFolderCount") or 0):
            continue
        room = _MAX_FOLDERS - len(out)
        if room <= 0 or listed >= _MAX_CHILD_LISTINGS:
            cut = True
            break
        listed += 1
        url = f"{box}/mailFolders/{_id(f.get('id'), 'id')}/childFolders?{_FOLDER_SELECT}"
        kids, more = await _folder_pages(graph, url, room)
        cut = cut or more
        name = str(f.get("displayName") or "")
        out += [_folder(k, name, name) for k in kids]
    return {"folders": out, "truncated": cut}


async def mail_attachment(graph: GraphClient, a: dict[str, Any], max_bytes: int) -> dict[str, Any]:
    mid, aid = _id(a.get("id"), "id"), _id(a.get("attachment_id"), "attachment_id")
    meta = await _get(graph, f"{_box(a)}/messages/{mid}/attachments/{aid}?$select=id,name,size,contentType")
    name = str(meta.get("name") or "")
    if "fileAttachment" not in str(meta.get("@odata.type") or "fileAttachment"):
        raise OpError("only file attachments can be read")
    if not name.lower().endswith(SUPPORTED):
        raise OpError(f"unsupported file type (supported: {', '.join(SUPPORTED)})")
    if int(meta.get("size") or 0) > max_bytes:
        raise OpError("attachment above the size limit", 413)
    try:
        data = await graph.download(f"{_box(a)}/messages/{mid}/attachments/{aid}/$value", max_bytes)
        text = extract_markdown(name, data)
    except GraphError as exc:
        _check(exc.status or 502)
        raise OpError(str(exc), 502) from exc
    except ExtractError as exc:
        raise OpError(f"could not extract text: {exc}", 422) from exc
    content, truncated = _text(text)
    return {"name": name, "content": content, "truncated": truncated}


# --- Teams (pack "teams") --------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]+>")
_BR_RE = re.compile(r"(?i)<\s*(br|/p|/div|/li)\s*/?>")


def _html_text(html: Any) -> str:
    import html as _html

    s = _BR_RE.sub("\n", str(html or ""))
    return _html.unescape(_TAG_RE.sub("", s)).strip()


def _teams_message(m: dict[str, Any]) -> dict[str, Any] | None:
    if m.get("messageType") != "message" or m.get("deletedDateTime"):
        return None  # system events / deleted messages
    body = m.get("body") or {}
    content = _html_text(body.get("content")) if body.get("contentType") == "html" else str(body.get("content") or "")
    who = (m.get("from") or {}).get("user") or (m.get("from") or {}).get("application") or {}
    text, truncated = _text(content, 4_000)
    return {
        "id": m.get("id"), "from": str(who.get("displayName") or ""), "created": m.get("createdDateTime"),
        "text": text, "truncated": truncated, "link": m.get("webUrl"),
        "attachments": [x.get("name") for x in m.get("attachments") or [] if x.get("name")][:10],
    }


def _members(c: dict[str, Any]) -> list[str]:
    return [str(m.get("displayName") or m.get("email") or "") for m in c.get("members") or []]


async def teams_chats(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, f"/me/chats?$expand=members&$top={_limit(a.get('limit'), 20, 50)}")
    return {"chats": [{"id": c.get("id"), "topic": c.get("topic"), "type": c.get("chatType"),
                       "members": _members(c), "updated": c.get("lastUpdatedDateTime"),
                       "link": c.get("webUrl")} for c in data.get("value", [])]}


async def teams_chat_get(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    c = await _get(graph, f"/me/chats/{_id(a.get('chat_id'), 'chat_id')}?$expand=members")
    return {"chat": {"id": c.get("id"), "topic": c.get("topic"), "type": c.get("chatType"),
                     "members": _members(c)}}


async def teams_chat_messages(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    cid = _id(a.get("chat_id"), "chat_id")
    data = await _get(graph, f"/me/chats/{cid}/messages?$top={_limit(a.get('limit'), 20, 50)}")
    return {"messages": [m for m in map(_teams_message, data.get("value", [])) if m]}


async def teams_list(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, "/me/joinedTeams?$select=id,displayName,description")
    return {"teams": [{"team_id": t.get("id"), "name": t.get("displayName"),
                       "description": _text(t.get("description"), 200)[0]} for t in data.get("value", [])]}


async def teams_channels(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, f"/teams/{_id(a.get('team_id'), 'team_id')}/channels?$select=id,displayName,membershipType")
    return {"channels": [{"channel_id": c.get("id"), "name": c.get("displayName"),
                          "type": c.get("membershipType")} for c in data.get("value", [])]}


async def teams_channel_get(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    tid, cid = _id(a.get("team_id"), "team_id"), _id(a.get("channel_id"), "channel_id")
    team = await _get(graph, f"/teams/{tid}?$select=id,displayName")
    chan = await _get(graph, f"/teams/{tid}/channels/{cid}?$select=id,displayName")
    return {"channel": {"team": team.get("displayName"), "name": chan.get("displayName")}}


async def teams_channel_messages(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    tid, cid = _id(a.get("team_id"), "team_id"), _id(a.get("channel_id"), "channel_id")
    data = await _get(graph, f"/teams/{tid}/channels/{cid}/messages?$top={_limit(a.get('limit'), 20, 50)}")
    return {"messages": [m for m in map(_teams_message, data.get("value", [])) if m]}


READ_OPS: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    "mail_search": mail_search, "mail_read": mail_read, "mail_folders": mail_folders,
    "mail_attachment": mail_attachment,
    "teams_chats": teams_chats, "teams_chat_get": teams_chat_get, "teams_chat_messages": teams_chat_messages,
    "teams_list": teams_list, "teams_channels": teams_channels, "teams_channel_get": teams_channel_get,
    "teams_channel_messages": teams_channel_messages,
    "cal_list": cal_list, "cal_get": cal_get,
    "sp_search": sp_search, "sp_list": sp_list, "sp_read": sp_read,
}


# --- writes ---------------------------------------------------------------------
# op -> delegated scope the user must have granted
WRITE_SCOPES = {
    "mail_draft": "Mail.ReadWrite", "mail_send": "Mail.Send",
    "cal_create": "Calendars.ReadWrite", "cal_update": "Calendars.ReadWrite",
    "cal_delete": "Calendars.ReadWrite", "sp_upload": "Files.ReadWrite.All",
    "mail_forward": "Mail.Send",
    "teams_chat_send": "ChatMessage.Send", "teams_channel_send": "ChannelMessage.Send",
    "teams_direct_send": "Chat.Create",
}
# ops that belong to an optional admin-enabled pack (M365Config.PACKS); the route refuses them
# (`pack_disabled`) while the pack is off. Ops not listed are always available.
OP_PACKS = {op: "teams" for op in (
    "teams_chats", "teams_chat_get", "teams_chat_messages", "teams_list", "teams_channels",
    "teams_channel_get", "teams_channel_messages", "teams_chat_send", "teams_channel_send",
    "teams_direct_send")}
# the ops that accept `mailbox` (pack "shared_mail") -> delegated scopes, any of which will do.
# Anything else given a mailbox is refused: it must never fall back to the user's own.
_SHARED_READ = ("Mail.Read.Shared", "Mail.ReadWrite.Shared")
_SHARED_WRITE = ("Mail.ReadWrite.Shared",)
_SHARED_SEND = ("Mail.Send.Shared",)
SHARED_MAIL_SCOPES = {
    **dict.fromkeys(("mail_search", "mail_read", "mail_folders", "mail_attachment", "mail_brief"), _SHARED_READ),
    **dict.fromkeys(("mail_draft", "mail_mark_read", "mail_flag", "mail_categorize", "mail_move",
                     "mail_delete", "mail_importance", "mail_folder_create"), _SHARED_WRITE),
    **dict.fromkeys(("mail_send", "mail_forward"), _SHARED_SEND),
}
MAX_TEAMS_CHARS = 28_000
_IMPORTANCE = ("low", "normal", "high")
MAX_RECIPIENTS = 50
MAX_UPLOAD_BYTES = 4 * 1_048_576  # simple upload limit of Graph
_EMAIL_RE = re.compile(r"^[^@\s<>,;\"']{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,}$")
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _emails(value: Any, field: str) -> list[str]:
    if value is None or value == "":
        return []
    items = value if isinstance(value, list) else [value]
    out = []
    for it in items:
        addr = str(it or "").strip()
        if not _EMAIL_RE.match(addr):
            raise OpError(f"{field}: invalid e-mail address")
        out.append(addr)
    return out


def _recips(addrs: list[str]) -> list[dict[str, Any]]:
    return [{"emailAddress": {"address": a}} for a in addrs]


def _message(a: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    to, cc, bcc = (_emails(a.get(k), k) for k in ("to", "cc", "bcc"))
    if len(to) + len(cc) + len(bcc) > MAX_RECIPIENTS:
        raise OpError(f"at most {MAX_RECIPIENTS} recipients")
    body = str(a.get("body") or "")
    if len(body) > 200_000:
        raise OpError("body too large")
    is_html = bool(a.get("html"))
    if is_markdown(a, OpError):
        body, is_html = to_html(body), True
    msg = {
        "subject": str(a.get("subject") or "")[:255],
        "body": {"contentType": "HTML" if is_html else "Text", "content": body},
        "toRecipients": _recips(to), "ccRecipients": _recips(cc), "bccRecipients": _recips(bcc),
    }
    if a.get("importance") is not None:
        if a["importance"] not in _IMPORTANCE:
            raise OpError("importance must be low|normal|high")
        msg["importance"] = a["importance"]
    return msg, to


async def _send(graph: GraphClient, method: str, url: str, body: Any = None, **kw: Any) -> Any:
    resp = await graph.request(method, url, json=body, **kw)  # writes are not retried blindly
    _check(resp.status_code)
    try:
        return resp.json() if resp.content else {}
    except ValueError:
        return {}


async def mail_draft(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    msg, _ = _message(a)
    d = await _send(graph, "POST", f"{_box(a)}/messages", msg)
    return {"draft_id": d.get("id"), "link": d.get("webLink"), "saved_in": "Drafts (not sent)"}


async def _send_composed(graph: GraphClient, a: dict[str, Any], mid: str, action: str,
                         payload: dict[str, Any] | None = None) -> None:
    """Reply/forward with formatted text. Graph's ``comment`` is not HTML and sending a
    ``body`` would drop the quoted history, so: Outlook builds the draft, our HTML goes on
    top of it and the draft is sent (needs Mail.ReadWrite, checked by the route)."""
    ours = to_html(str(a.get("body") or "")[:200_000])
    draft = await _send(graph, "POST", f"{_box(a)}/messages/{mid}/{action}", payload)
    did = _id(draft.get("id"), "draft id")
    try:
        quoted = draft.get("body") or {}
        content = str(quoted.get("content") or "")
        if str(quoted.get("contentType") or "").lower() != "html":
            content = html.escape(content).replace("\n", "<br>")
        at = re.search(r"<body\b[^>]*>", content, re.IGNORECASE)
        cut = at.end() if at else 0
        await _send(graph, "PATCH", f"{_box(a)}/messages/{did}", {"body": {
            "contentType": "HTML", "content": f"{content[:cut]}<div>{ours}</div><br>{content[cut:]}"}})
        await _send(graph, "POST", f"{_box(a)}/messages/{did}/send")
    except OpError as exc:
        raise OpError(f"{exc} — nothing was sent; an unsent draft was left in Drafts", exc.status,
                      exc.graph_code, exc.request_id) from None


async def mail_send(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    reply_to = a.get("reply_to_id")
    if reply_to:
        if a.get("importance") is not None:
            raise OpError("importance cannot be set on a reply")
        action = "replyAll" if a.get("reply_all") else "reply"
        if is_markdown(a, OpError):
            await _send_composed(graph, a, _id(reply_to, "reply_to_id"),
                                 "createReplyAll" if a.get("reply_all") else "createReply")
            return {"sent": True, "reply": action}
        await _send(graph, "POST", f"{_box(a)}/messages/{_id(reply_to, 'reply_to_id')}/{action}",
                    {"comment": str(a.get("body") or "")[:200_000]})
        return {"sent": True, "reply": action}
    msg, to = _message(a)
    if not to:
        raise OpError("to is required")
    await _send(graph, "POST", f"{_box(a)}/sendMail", {"message": msg, "saveToSentItems": True})
    return {"sent": True}


async def mail_forward(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    if a.get("importance") is not None:
        raise OpError("importance cannot be set on a forward")
    to = _emails(a.get("to"), "to")
    if not to:
        raise OpError("to is required")
    if len(to) > MAX_RECIPIENTS:
        raise OpError(f"at most {MAX_RECIPIENTS} recipients")
    if is_markdown(a, OpError):
        await _send_composed(graph, a, _id(a.get("id"), "id"), "createForward", {"toRecipients": _recips(to)})
        return {"sent": True, "forwarded_to": to}
    await _send(graph, "POST", f"{_box(a)}/messages/{_id(a.get('id'), 'id')}/forward",
                {"toRecipients": _recips(to), "comment": str(a.get("body") or "")[:200_000]})
    return {"sent": True, "forwarded_to": to}


def _teams_body(a: dict[str, Any]) -> dict[str, Any]:
    text = str(a.get("body") or "").strip()
    if not text:
        raise OpError("body is required")
    kind = "text"
    if is_markdown(a, OpError):
        text, kind = to_html(text), "html"
    if len(text) > MAX_TEAMS_CHARS:
        raise OpError("message too large (28000 characters max)", 413)
    return {"body": {"contentType": kind, "content": text}}


def _no_subject(a: dict[str, Any]) -> None:
    if a.get("subject"):
        raise OpError("subject only exists on channel posts; in a chat start the body with '# Title' "
                      "and format=markdown")


async def teams_chat_send(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    _no_subject(a)
    m = await _send(graph, "POST", f"/chats/{_id(a.get('chat_id'), 'chat_id')}/messages", _teams_body(a))
    return {"sent": True, "message_id": m.get("id"), "link": m.get("webUrl")}


async def teams_direct_send(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    """1:1 message by e-mail: opens the chat (Graph returns the existing one, if any) and sends."""
    to = _emails(a.get("to"), "to")
    if len(to) != 1:
        raise OpError("to must be exactly one e-mail address")
    _no_subject(a)
    message = _teams_body(a)  # validated before anything is created
    me = await _get(graph, "/me?$select=id,userPrincipalName,mail")
    if to[0].lower() in {str(me.get(k) or "").lower() for k in ("userPrincipalName", "mail")}:
        raise OpError("to is the user's own address; pick another recipient")
    chat = {"chatType": "oneOnOne", "members": [{
        "@odata.type": "#microsoft.graph.aadUserConversationMember", "roles": ["owner"],
        "user@odata.bind": f"{graph.base}/users('{who}')",
    } for who in (_id(me.get("id"), "user id"), quote(to[0], safe="@"))]}
    try:
        created = await _send(graph, "POST", "/chats", chat)
    except OpError as exc:
        if exc.status in (400, 404):
            raise OpError("recipient not found in the organization; use their Teams sign-in e-mail "
                          "(guests and external people are not supported)", exc.status) from None
        raise
    chat_id = created.get("id")
    m = await _send(graph, "POST", f"/chats/{_id(chat_id, 'chat_id')}/messages", message)
    return {"sent": True, "chat_id": chat_id, "message_id": m.get("id"), "link": m.get("webUrl")}


async def teams_channel_send(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    tid, cid = _id(a.get("team_id"), "team_id"), _id(a.get("channel_id"), "channel_id")
    message = _teams_body(a)
    if a.get("subject"):
        message["subject"] = str(a["subject"])[:255]
    m = await _send(graph, "POST", f"/teams/{tid}/channels/{cid}/messages", message)
    return {"sent": True, "message_id": m.get("id"), "link": m.get("webUrl")}


def _event_body(a: dict[str, Any], *, creating: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    tz = str(a.get("timezone") or "UTC")[:64]
    if "subject" in a:
        out["subject"] = str(a["subject"] or "")[:255]
    for k in ("start", "end"):
        if a.get(k):
            out[k] = {"dateTime": str(a[k])[:40], "timeZone": tz}
    if creating and not (out.get("subject") and out.get("start") and out.get("end")):
        raise OpError("subject, start and end are required")
    if "location" in a:
        out["location"] = {"displayName": str(a["location"] or "")[:255]}
    markdown = is_markdown(a, OpError)
    if "body" in a:
        content = str(a["body"] or "")[:100_000]
        out["body"] = {"contentType": "HTML" if markdown else "Text",
                       "content": to_html(content) if markdown else content}
    if "all_day" in a:
        out["isAllDay"] = bool(a["all_day"])
    if a.get("online_meeting") and creating:
        out["isOnlineMeeting"] = True
        out["onlineMeetingProvider"] = "teamsForBusiness"
    if "attendees" in a:
        att = _emails(a["attendees"], "attendees")
        if len(att) > MAX_RECIPIENTS:
            raise OpError(f"at most {MAX_RECIPIENTS} attendees")
        out["attendees"] = [{**r, "type": "required"} for r in _recips(att)]
    if not out:
        raise OpError("nothing to change")
    return out


async def cal_create(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    e = await _send(graph, "POST", "/me/events", _event_body(a, creating=True))
    return {"event_id": e.get("id"), "link": e.get("webLink")}


async def cal_update(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    body = _event_body({k: v for k, v in a.items() if k != "id"}, creating=False)
    e = await _send(graph, "PATCH", f"/me/events/{_id(a.get('id'), 'id')}", body)
    return {"event_id": e.get("id") or a.get("id"), "updated": sorted(body)}


async def cal_delete(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    await _send(graph, "DELETE", f"/me/events/{_id(a.get('id'), 'id')}")
    return {"deleted": True}


async def sp_upload(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    name = str(a.get("name") or "").strip()
    if not name or name in (".", "..") or _BAD_NAME.search(name) or len(name) > 200:
        raise OpError("name must be a plain file name (no / \\ : * ? \" < > |)")
    content = str(a.get("content") or "").encode("utf-8")
    drive = _drive_path(a)
    parent = f"/items/{_id(a['parent_id'], 'parent_id')}" if a.get("parent_id") else "/root"
    behavior = "replace" if a.get("overwrite") else "fail"  # never overwrite unless asked
    if len(content) > MAX_UPLOAD_BYTES:
        from .m365_ops_files import MAX_LARGE_UPLOAD_BYTES, upload_session

        if len(content) > MAX_LARGE_UPLOAD_BYTES:
            raise OpError("content above the 25 MB upload limit", 413)
        return await upload_session(graph, drive, parent, name, content, behavior)
    resp = await graph.request(
        "PUT",
        f"{drive}{parent}:/{quote(name, safe='')}:/content?@microsoft.graph.conflictBehavior={behavior}",
        content=content, headers={"Content-Type": "application/octet-stream"},
    )
    if resp.status_code == 409:
        raise OpError("a file with that name already exists (set overwrite to replace it)", 409)
    _check(resp.status_code)
    item = resp.json() if resp.content else {}
    return {"item_id": item.get("id"), "link": item.get("webUrl"), "size": len(content)}


WRITE_OPS: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    "mail_draft": mail_draft, "mail_send": mail_send,
    "cal_create": cal_create, "cal_update": cal_update, "cal_delete": cal_delete,
    "sp_upload": sp_upload, "mail_forward": mail_forward,
    "teams_chat_send": teams_chat_send, "teams_channel_send": teams_channel_send,
    "teams_direct_send": teams_direct_send,
}


# optional modules register their ops here (imported last: they use the helpers above)
from . import m365_ops_files as _files  # noqa: E402

from . import m365_ops_work as _work  # noqa: E402

READ_OPS.update(_files.READ_OPS)
WRITE_OPS.update(_files.WRITE_OPS)
WRITE_SCOPES.update(_files.WRITE_SCOPES)
OP_PACKS.update(_files.OP_PACKS)
READ_OPS.update(_work.READ_OPS)
WRITE_OPS.update(_work.WRITE_OPS)
WRITE_SCOPES.update(_work.WRITE_SCOPES)
OP_PACKS.update(_work.OP_PACKS)
