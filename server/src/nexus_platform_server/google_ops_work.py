# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Google operations of the optional packs: Tasks (``tasks``), contact lookup (``people``) and
Google Chat (``chat``, Workspace accounts only). Same contract as ``google_ops``."""

from __future__ import annotations

import datetime as dt
from typing import Any

from .google_client import GoogleClient, GoogleOpError
from .google_ops import Args, Op, _id, _limit, _text, gather, when
from .rich_text import is_markdown

_G = "https://www.googleapis.com/auth/"
MAX_CHAT_BYTES = 32_000  # Google's limit for one message


# --- Tasks ------------------------------------------------------------------------


def _tasks(a: Args, task: bool = False) -> str:
    path = f"/lists/{_id(a.get('list_id') or '@default', 'list_id')}/tasks"
    return f"{path}/{_id(a.get('id'), 'id')}" if task else path


def _task(t: dict[str, Any]) -> dict[str, Any]:
    return {"id": t.get("id"), "title": t.get("title") or "", "notes": _text(t.get("notes"), 1000)[0],
            "due": str(t.get("due") or "")[:10], "completed": t.get("status") == "completed",
            "parent_id": t.get("parent"), "link": t.get("webViewLink")}


def _task_body(a: Args) -> dict[str, Any]:
    body: dict[str, Any] = {}
    for key, cap in (("title", 1024), ("notes", 8192)):
        if a.get(key) is not None:
            body[key] = str(a[key])
            if len(body[key]) > cap:
                raise GoogleOpError(f"{key} is too long (max {cap} characters)")
    if a.get("due"):  # Google keeps only the date: send the date the caller wrote, not its UTC day
        body["due"] = f"{when(a['due'], None).date().isoformat()}T00:00:00.000Z"
    return body


async def gtasks_lists(g: GoogleClient, _a: Args) -> dict[str, Any]:
    rows = (await g.get("tasks", "/users/@me/lists", maxResults=100)).get("items") or []
    return {"lists": [{"id": x.get("id"), "name": x.get("title")} for x in rows]}


async def gtasks_list(g: GoogleClient, a: Args) -> dict[str, Any]:
    done = a.get("show_completed") is True
    params: dict[str, Any] = {"maxResults": _limit(a.get("limit"), 50, 100), "showCompleted": str(done).lower(),
                              "showHidden": str(done).lower(), "showAssigned": "true"}
    if a.get("due_before"):  # exclusive upper bound, by date
        params["dueMax"] = f"{when(a['due_before'], None).date().isoformat()}T00:00:00.000Z"
    data = await g.get("tasks", _tasks(a), **params)
    return {"tasks": [_task(t) for t in data.get("items") or []], "more": bool(data.get("nextPageToken"))}


async def gtasks_get(g: GoogleClient, a: Args) -> dict[str, Any]:
    """One task, for approval cards."""
    return {"task": _task(await g.get("tasks", _tasks(a, task=True)))}


async def gtasks_create(g: GoogleClient, a: Args) -> dict[str, Any]:
    if not str(a.get("title") or "").strip():
        raise GoogleOpError("title is required")
    return {"created": True, "task": _task(await g.call("POST", "tasks", _tasks(a), json=_task_body(a)))}


async def gtasks_update(g: GoogleClient, a: Args) -> dict[str, Any]:
    body = _task_body(a)
    if not body:
        raise GoogleOpError("nothing to change: give title, notes or due")
    return {"updated": True, "task": _task(await g.call("PATCH", "tasks", _tasks(a, task=True), json=body))}


async def gtasks_complete(g: GoogleClient, a: Args) -> dict[str, Any]:
    t = await g.call("PATCH", "tasks", _tasks(a, task=True), json={"status": "completed"})
    return {"completed": True, "task": _task(t)}


# --- People -----------------------------------------------------------------------


async def gpeople_find(g: GoogleClient, a: Args) -> dict[str, Any]:
    """Name or e-mail -> people, from saved contacts, people the user wrote to, and (Workspace)
    the company directory. A source that fails is reported; only all failing is an error."""
    query = str(a.get("query") or "").strip()
    if not query:
        raise GoogleOpError("query is required")
    limit = _limit(a.get("limit"), 10, 30)
    base = {"readMask": "names,emailAddresses,phoneNumbers", "pageSize": limit}
    sources = [("contacts", "/people:searchContacts"), ("other_contacts", "/otherContacts:search")]
    if g.hd:
        sources.append(("directory", "/people:searchDirectoryPeople"))

    async def one(src: tuple[str, str]) -> tuple[str, list[dict[str, Any]] | GoogleOpError]:
        name, path = src
        try:
            if name == "directory":
                data = await g.get("people", path, query=query, sources="DIRECTORY_SOURCE_TYPE_DOMAIN_PROFILE", **base)
                return name, data.get("people") or []
            await g.get("people", path, query="", **base)  # Google asks for this to refresh its search cache
            data = await g.get("people", path, query=query, **base)
            return name, [r.get("person") or {} for r in data.get("results") or []]
        except GoogleOpError as exc:
            return name, exc

    found: dict[str, dict[str, Any]] = {}
    failed: list[GoogleOpError] = []
    skipped: list[str] = []
    for name, rows in await gather(sources, one):
        if isinstance(rows, GoogleOpError):
            failed.append(rows)
            skipped.append(name)
            continue
        for p in rows:
            emails = [str(e["value"]) for e in p.get("emailAddresses") or [] if e.get("value")]
            row = {"name": ((p.get("names") or [{}])[0]).get("displayName", ""), "emails": emails[:5],
                   "phones": [str(x["value"]) for x in p.get("phoneNumbers") or [] if x.get("value")][:3],
                   "source": name}
            if row["name"] or emails:
                found.setdefault((emails or [row["name"]])[0].casefold(), row)
    if len(failed) == len(sources):
        raise failed[0]
    return {"people": list(found.values())[:limit], "sources_unavailable": skipped}


# --- Chat -------------------------------------------------------------------------


def _space(a: Args) -> str:
    sid = str(a.get("space") or "").strip().removeprefix("spaces/")
    if "/" in sid:
        raise GoogleOpError("space must be the id returned by action=spaces")
    return f"/spaces/{_id(sid, 'space')}"


def _who(user: dict[str, Any]) -> str:
    """Google names only people who share the space with the user; the rest stay ids."""
    return str(user.get("displayName") or user.get("name") or "")


def _space_row(s: dict[str, Any]) -> dict[str, Any]:
    return {"space": s.get("name"), "name": s.get("displayName") or "",
            "type": str(s.get("spaceType") or "").lower(), "last_active": s.get("lastActiveTime")}


async def _members(g: GoogleClient, space: str) -> tuple[list[str], bool]:
    data = await g.get("chat", f"{space}/members", pageSize=20)
    return [_who(m.get("member") or {}) for m in data.get("memberships") or []], bool(data.get("nextPageToken"))


async def gchat_spaces(g: GoogleClient, a: Args) -> dict[str, Any]:
    data = await g.get("chat", "/spaces", pageSize=_limit(a.get("limit"), 50, 100))
    rows = [_space_row(s) for s in data.get("spaces") or []]

    async def fill(row: dict[str, Any]) -> None:  # direct messages have no name: show who is in them
        try:
            row["members"], row["more_members"] = await _members(g, _space(row))
        except GoogleOpError:
            row["members"] = []

    await gather([r for r in rows if not r["name"]][:25], fill)
    return {"spaces": rows, "more": bool(data.get("nextPageToken"))}


async def gchat_space(g: GoogleClient, a: Args) -> dict[str, Any]:
    """Name and members of one space, for approval cards."""
    row = _space_row(await g.get("chat", _space(a)))
    members, more = await _members(g, _space(a))
    return {"target": {**row, "members": members, "more_members": more}}


async def gchat_messages(g: GoogleClient, a: Args) -> dict[str, Any]:
    params: dict[str, Any] = {"pageSize": _limit(a.get("limit"), 25, 50), "orderBy": "createTime DESC"}
    if a.get("since"):
        params["filter"] = f'createTime > "{when(a["since"], None).astimezone(dt.UTC).isoformat()}"'
    data = await g.get("chat", f"{_space(a)}/messages", **params)
    return {"messages": [{
        "id": m.get("name"), "from": _who(m.get("sender") or {}), "at": m.get("createTime"),
        "text": _text(m.get("text"), 4000)[0], "thread": (m.get("thread") or {}).get("name"),
        "attachments": len(m.get("attachment") or []),
    } for m in data.get("messages") or []], "more": bool(data.get("nextPageToken"))}


async def gchat_send(g: GoogleClient, a: Args) -> dict[str, Any]:
    text = str(a.get("text") or "")
    if not text.strip():
        raise GoogleOpError("text is required")
    if len(text.encode()) > MAX_CHAT_BYTES - 1000:  # the limit counts the whole message
        raise GoogleOpError("text is too long for one Chat message", 413, "too_large")
    message = {"text": text}
    if is_markdown(a, GoogleOpError):
        message["markupSyntax"] = "MARKUP_SYNTAX_MARKDOWN"  # Chat parses it; no conversion here
    m = await g.call("POST", "chat", f"{_space(a)}/messages", json=message)
    return {"sent": True, "id": m.get("name")}


def _pack(pack: str, scopes: tuple[str, ...], *funcs: Any, write: bool = False) -> dict[str, Op]:
    return {f.__name__: Op(f, tuple(_G + s for s in scopes), write=write, pack=pack) for f in funcs}


OPS: dict[str, Op] = {
    **_pack("tasks", ("tasks.readonly", "tasks"), gtasks_lists, gtasks_list, gtasks_get),
    **_pack("tasks", ("tasks",), gtasks_create, gtasks_update, gtasks_complete, write=True),
    **_pack("people", ("contacts.readonly", "contacts.other.readonly", "directory.readonly"), gpeople_find),
    **_pack("chat", ("chat.spaces.readonly",), gchat_spaces, gchat_space),
    **_pack("chat", ("chat.messages.readonly",), gchat_messages),
    **_pack("chat", ("chat.messages.create",), gchat_send, write=True),
}
