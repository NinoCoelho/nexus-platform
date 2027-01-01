# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 productivity operations: organise mail in batches, mailbox auto-reply,
scheduling (find times, free/busy, respond), tasks (To Do + Planner), people/search and
meeting transcripts, folders and inbox rules. Registered into ``m365_ops`` (see the bottom of that module).

Rules: batch ops take at most 50 ids and the human approves ONE card that lists them; deleting
mail only moves it to Deleted Items; nothing here sends mail; free/busy never exposes meeting
subjects; transcripts and message text are third-party DATA; ids are always ``quote``d. An inbox
rule outlives the conversation, so rules can never forward, redirect, delete or bury mail.
"""

from __future__ import annotations

import html
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from .graph import GraphClient, GraphError
from .m365_ops import (
    _IMPORTANCE, _WELL_KNOWN_FOLDERS, OpError, _addr, _box, _check, _emails, _get, _id, _limit, _send, _text,
)
from .rich_text import is_markdown, to_html

MAX_BATCH = 50
_FLAGS = ("notFlagged", "flagged", "complete")
_AUTO_STATUS = ("disabled", "alwaysEnabled", "scheduled")
_AUDIENCE = ("none", "contactsOnly", "all")


# --- $batch ------------------------------------------------------------------------


async def _batch(graph: GraphClient, reqs: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """Graph JSON batching, 20 per call. Returns (status, body) per request, in order."""
    out: list[tuple[int, dict[str, Any]]] = []
    for i in range(0, len(reqs), 20):
        chunk = [{"id": str(n), **r} for n, r in enumerate(reqs[i:i + 20])]
        resp = await graph.request("POST", "/$batch", json={"requests": chunk})
        _check(resp.status_code)
        by = {int(x.get("id", -1)): x for x in (resp.json() or {}).get("responses", [])}
        for n in range(len(chunk)):
            r = by.get(n) or {}
            body = r.get("body")
            out.append((int(r.get("status") or 0), body if isinstance(body, dict) else {}))
    return out


def _ids(a: dict[str, Any]) -> list[str]:
    raw = a.get("ids")
    if raw is None and a.get("id"):
        raw = [a["id"]]
    if not isinstance(raw, list) or not raw:
        raise OpError("ids is required (a list of message ids)")
    if len(raw) > MAX_BATCH:
        raise OpError(f"at most {MAX_BATCH} messages per call")
    return list(dict.fromkeys(_id(x, "ids") for x in raw))


def _result(ids: list[str], res: list[tuple[int, dict[str, Any]]]) -> dict[str, Any]:
    failed = [i for i, (st, _) in zip(ids, res, strict=True) if not 200 <= st < 300]
    if len(failed) == len(ids):
        raise OpError("Microsoft 365 rejected every item (not found or not allowed)", 404)
    return {"done": len(ids) - len(failed), "failed": len(failed)}


# --- mail organisation -------------------------------------------------------------


async def mail_brief(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    """Subject/sender of several messages (so the approval card can list what will change)."""
    ids = _ids(a)
    res = await _batch(graph, [{"method": "GET", "url": f"{_box(a)}/messages/{i}?$select=id,subject,from,receivedDateTime"}
                               for i in ids])
    msgs = [{"id": b.get("id") or i, "subject": b.get("subject"), "from": _addr(b.get("from")),
             "received": b.get("receivedDateTime"), "found": 200 <= st < 300} for i, (st, b) in zip(ids, res, strict=True)]
    if not any(m["found"] for m in msgs):
        raise OpError("none of the messages was found", 404)
    return {"messages": msgs}


async def _patch_each(graph: GraphClient, a: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    ids = _ids(a)
    res = await _batch(graph, [{"method": "PATCH", "url": f"{_box(a)}/messages/{i}", "body": body,
                                "headers": {"Content-Type": "application/json"}} for i in ids])
    return _result(ids, res)


async def mail_mark_read(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    return await _patch_each(graph, a, {"isRead": a.get("read") is not False})


async def mail_flag(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    status = str(a.get("flag") or "flagged")
    if status not in _FLAGS:
        raise OpError(f"flag must be one of {', '.join(_FLAGS)}")
    flag: dict[str, Any] = {"flagStatus": status}
    if a.get("start") or a.get("due"):
        if status != "flagged":
            raise OpError("start and due are only allowed with flag=flagged")
        flag |= _follow_up(a)
    return await _patch_each(graph, a, {"flag": flag})


def _follow_up(a: dict[str, Any]) -> dict[str, Any]:
    """Graph refuses a due date without a start date, so one is filled in."""
    tz = str(a.get("timezone") or "UTC")[:64]
    when: dict[str, datetime] = {}
    for key in ("start", "due"):
        raw = str(a.get(key) or "").strip()
        if not raw:
            continue
        try:
            value = datetime.fromisoformat(raw)
        except ValueError:
            raise OpError(f"{key} must be an ISO 8601 date or date-time") from None
        if value.tzinfo is not None:
            raise OpError(f"{key} must have no UTC offset; send `timezone` instead")
        when[key] = value
    if "start" not in when:
        today = datetime.combine(datetime.now(timezone.utc).date(), datetime.min.time())
        when["start"] = min(today, when["due"])
    if "due" in when and when["due"] < when["start"]:
        raise OpError("due cannot be before start")
    names = {"start": "startDateTime", "due": "dueDateTime"}
    return {names[k]: {"dateTime": v.isoformat(), "timeZone": tz} for k, v in when.items()}


async def mail_importance(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    if a.get("importance") not in _IMPORTANCE:
        raise OpError("importance must be low|normal|high")
    return await _patch_each(graph, a, {"importance": a["importance"]})


async def mail_categorize(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    cats = a.get("categories")
    if not isinstance(cats, list) or len(cats) > 10 or not all(isinstance(c, str) and 1 <= len(c.strip()) <= 50 for c in cats):
        raise OpError("categories must be a list of up to 10 names (empty list clears them)")
    return await _patch_each(graph, a, {"categories": [c.strip() for c in cats]})


async def _move_each(graph: GraphClient, box: str, ids: list[str], dest: str) -> dict[str, Any]:
    res = await _batch(graph, [{"method": "POST", "url": f"{box}/messages/{i}/move", "body": {"destinationId": dest},
                                "headers": {"Content-Type": "application/json"}} for i in ids])
    return _result(ids, res)


async def mail_move(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    raw = str(a.get("folder") or "").strip()
    dest = _WELL_KNOWN_FOLDERS.get(raw.lower())
    if dest is None:
        if not raw:
            raise OpError("folder is required")
        # a folder id travels in the JSON body (not a path): validate its charset only
        _id(raw, "folder")
        dest = raw
    return await _move_each(graph, _box(a), _ids(a), dest)


async def mail_delete(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    out = await _move_each(graph, _box(a), _ids(a), "deleteditems")
    return {**out, "note": "moved to Deleted Items (restorable by the user)"}


# --- folders -----------------------------------------------------------------------


async def mail_folder_create(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    name = str(a.get("name") or "").strip()
    if not name or len(name) > 128 or any(ord(c) < 32 for c in name):
        raise OpError("name is required (up to 128 characters)")
    parent = str(a.get("parent") or "").strip()
    url = f"{_box(a)}/mailFolders"
    if parent:
        url += f"/{_WELL_KNOWN_FOLDERS.get(parent.lower()) or _id(parent, 'parent')}/childFolders"
    f = await _send(graph, "POST", url, {"displayName": name})  # Graph answers 409 to a duplicate
    return {"folder_id": f.get("id"), "name": f.get("displayName") or name}


# --- inbox rules (pack "mailbox") ----------------------------------------------------

_RULES = "/me/mailFolders/inbox/messageRules"
_CONDITIONS = {"from": "fromAddresses", "sender_contains": "senderContains",
               "subject_contains": "subjectContains", "body_contains": "bodyContains"}
_ACTIONS = ("move_to", "mark_read", "categories", "importance", "stop")
# moving mail here is deleting or hiding it
_NO_RULE_TARGETS = ("deleteditems", "junkemail", "recoverableitemsdeletions")


def _strings(value: Any, field: str) -> list[str]:
    items = value if isinstance(value, list) else [value]
    if not 1 <= len(items) <= 10 or not all(isinstance(x, str) and 1 <= len(x.strip()) <= 100 for x in items):
        raise OpError(f"{field} must be 1 to 10 texts of up to 100 characters")
    return [x.strip() for x in items]


def _rule_part(a: dict[str, Any], key: str, allowed: Any) -> dict[str, Any]:
    part = a.get(key)
    if not isinstance(part, dict) or not part:
        raise OpError(f"{key} is required (an object with: {', '.join(allowed)})")
    if set(part) - set(allowed):
        # no forward / redirect / delete: an e-mail could talk the agent into creating one
        raise OpError(f"{key} only accepts: {', '.join(allowed)}")
    return part


async def _rule_target(graph: GraphClient, raw: Any) -> str:
    """The id of the folder a rule may move mail to (never trash or junk, nor inside them)."""
    value = str(raw or "").strip()
    if not value:
        raise OpError("move_to must be a folder name or id")
    blocked = set()
    for name in _NO_RULE_TARGETS:
        resp = await graph.request("GET", f"/me/mailFolders/{name}?$select=id", retry_429=True)
        if resp.status_code == 404:
            continue
        _check(resp.status_code, resp)
        blocked.add(resp.json().get("id"))
    ref = _WELL_KNOWN_FOLDERS.get(value.lower()) or _id(value, "move_to")
    first = ""
    for _ in range(10):  # up the parents
        f = await _get(graph, f"/me/mailFolders/{ref}?$select=id,parentFolderId")
        if f.get("id") in blocked:
            raise OpError("a rule cannot move mail to Deleted Items or Junk")
        first = first or str(f.get("id") or "")
        parent = f.get("parentFolderId")
        if not parent:
            return first
        resp = await graph.request("GET", f"/me/mailFolders/{_id(parent, 'folder')}?$select=id", retry_429=True)
        if resp.status_code == 404:  # reached the hidden mailbox root
            return first
        _check(resp.status_code, resp)
        ref = _id(parent, "folder")
    raise OpError("folder is nested too deep for a rule")


async def _rules(graph: GraphClient) -> list[dict[str, Any]]:
    return (await _get(graph, _RULES)).get("value", [])


async def mail_rules(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    return {"rules": [{
        "rule_id": r.get("id"), "name": r.get("displayName"), "enabled": r.get("isEnabled"),
        "sequence": r.get("sequence"), "conditions": r.get("conditions") or {},
        "actions": r.get("actions") or {}, "exceptions": r.get("exceptions") or {},
    } for r in await _rules(graph)]}


async def mail_rule_create(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    name = str(a.get("name") or "").strip()
    if not name or len(name) > 128:
        raise OpError("name is required (up to 128 characters)")
    conditions: dict[str, Any] = {}
    for key, value in _rule_part(a, "conditions", _CONDITIONS).items():
        if key == "from":
            who = _emails(value, "from")
            if not 1 <= len(who) <= 10:
                raise OpError("from must be 1 to 10 e-mail addresses")
            conditions[_CONDITIONS[key]] = [{"emailAddress": {"address": x}} for x in who]
        else:
            conditions[_CONDITIONS[key]] = _strings(value, key)
    part = _rule_part(a, "actions", _ACTIONS)
    actions: dict[str, Any] = {}
    for flag, graph_name in (("mark_read", "markAsRead"), ("stop", "stopProcessingRules")):
        if part.get(flag) not in (None, True, False):
            raise OpError(f"{flag} must be true or false")
        if part.get(flag):
            actions[graph_name] = True
    if part.get("categories") is not None:
        actions["assignCategories"] = _strings(part["categories"], "categories")
    if part.get("importance") is not None:
        if part["importance"] not in _IMPORTANCE:
            raise OpError("importance must be low|normal|high")
        actions["markImportance"] = part["importance"]
    if part.get("move_to") is not None:
        actions["moveToFolder"] = await _rule_target(graph, part["move_to"])
    if not set(actions) - {"stopProcessingRules"}:
        raise OpError("actions needs at least one of: move_to, mark_read, categories, importance")
    order = max((int(r.get("sequence") or 0) for r in await _rules(graph)), default=0) + 1
    r = await _send(graph, "POST", _RULES, {"displayName": name, "sequence": order, "isEnabled": True,
                                            "conditions": conditions, "actions": actions})
    return {"rule_id": r.get("id"), "name": name, "enabled": True}


async def mail_rule_delete(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    await _send(graph, "DELETE", f"{_RULES}/{_id(a.get('rule_id'), 'rule_id')}")
    return {"deleted": True}


# --- mailbox auto-reply (pack "mailbox") ----------------------------------------------


def _reply_html(text: Any) -> str:
    return html.escape(str(text or "")[:10_000]).replace("\n", "<br>")


async def mailbox_auto_reply_get(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    s = await _get(graph, "/me/mailboxSettings/automaticRepliesSetting")
    return {"auto_reply": {
        "status": s.get("status"), "audience": s.get("externalAudience"),
        "start": (s.get("scheduledStartDateTime") or {}).get("dateTime"),
        "end": (s.get("scheduledEndDateTime") or {}).get("dateTime"),
        "internal": _text(s.get("internalReplyMessage"), 1000)[0],
        "external": _text(s.get("externalReplyMessage"), 1000)[0],
    }}


async def mailbox_auto_reply_set(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    status = str(a.get("status") or "")
    if status not in _AUTO_STATUS:
        raise OpError(f"status must be one of {', '.join(_AUTO_STATUS)}")
    s: dict[str, Any] = {"status": status}
    if status != "disabled":
        audience = str(a.get("audience") or "none")
        if audience not in _AUDIENCE:
            raise OpError(f"audience must be one of {', '.join(_AUDIENCE)}")
        msg = a.get("message")
        if not str(msg or "").strip():
            raise OpError("message is required")
        render = _reply_html
        if is_markdown(a, OpError):
            def render(text: Any) -> str:
                return to_html(str(text or "")[:10_000])
        s |= {"externalAudience": audience, "internalReplyMessage": render(msg),
              "externalReplyMessage": render(a.get("external_message") or msg)}
    if status == "scheduled":
        tz = str(a.get("timezone") or "UTC")[:64]
        if not (a.get("start") and a.get("end")):
            raise OpError("start and end are required when scheduled")
        s["scheduledStartDateTime"] = {"dateTime": str(a["start"])[:40], "timeZone": tz}
        s["scheduledEndDateTime"] = {"dateTime": str(a["end"])[:40], "timeZone": tz}
    resp = await graph.request("PATCH", "/me/mailboxSettings", json={"automaticRepliesSetting": s})
    _check(resp.status_code)
    return {"status": status}


# --- scheduling (pack "people": needs Calendars.Read.Shared) --------------------------------


def _window(a: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    start, end = str(a.get("start") or "").strip(), str(a.get("end") or "").strip()
    if not start or not end:
        raise OpError("start and end (ISO 8601) are required")
    tz = str(a.get("timezone") or "UTC")[:64]
    return {"dateTime": start[:40], "timeZone": tz}, {"dateTime": end[:40], "timeZone": tz}


def _people(a: dict[str, Any], field: str = "attendees") -> list[str]:
    who = _emails(a.get(field), field)
    if not who:
        raise OpError(f"{field} is required")
    if len(who) > 20:
        raise OpError("at most 20 people")
    return who


async def cal_find_times(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    start, end = _window(a)
    minutes = _limit(a.get("duration_minutes"), 30, 480)
    body = {
        "attendees": [{"type": "required", "emailAddress": {"address": x}} for x in _people(a)],
        "timeConstraint": {"activityDomain": "work", "timeSlots": [{"start": start, "end": end}]},
        "meetingDuration": f"PT{minutes}M", "maxCandidates": _limit(a.get("limit"), 5, 10),
    }
    resp = await graph.request("POST", "/me/findMeetingTimes", json=body, retry_429=True,
                               headers={"Prefer": f'outlook.timezone="{start["timeZone"]}"'})
    _check(resp.status_code)
    data = resp.json() or {}
    return {"suggestions": [{
        "start": (s.get("meetingTimeSlot") or {}).get("start", {}).get("dateTime"),
        "end": (s.get("meetingTimeSlot") or {}).get("end", {}).get("dateTime"),
        "confidence": s.get("confidence"),
        "attendees": [{"email": ((x.get("attendee") or {}).get("emailAddress") or {}).get("address"),
                       "availability": x.get("availability")} for x in s.get("attendeeAvailability", [])],
    } for s in data.get("meetingTimeSuggestions", [])], "reason": data.get("emptySuggestionsReason") or None}


async def cal_free_busy(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    start, end = _window(a)
    body = {"schedules": _people(a, "people"), "startTime": start, "endTime": end, "availabilityViewInterval": 30}
    resp = await graph.request("POST", "/me/calendar/getSchedule", json=body, retry_429=True)
    _check(resp.status_code)
    return {"schedules": [{
        "person": s.get("scheduleId"), "view_30min": s.get("availabilityView"),  # 0 free 1 tentative 2 busy 3 oof 4 elsewhere
        "busy": [{"status": i.get("status"), "start": (i.get("start") or {}).get("dateTime"),
                  "end": (i.get("end") or {}).get("dateTime")} for i in s.get("scheduleItems", [])][:50],
    } for s in (resp.json() or {}).get("value", [])]}  # subjects are deliberately NOT returned


async def cal_respond(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    verb = {"accept": "accept", "decline": "decline", "tentative": "tentativelyAccept"}.get(str(a.get("response") or ""))
    if not verb:
        raise OpError("response must be accept|decline|tentative")
    resp = await graph.request(
        "POST", f"/me/events/{_id(a.get('id'), 'id')}/{verb}",
        json={"comment": str(a.get("comment") or "")[:2000], "sendResponse": a.get("send_response") is not False},
    )
    _check(resp.status_code)
    return {"responded": a.get("response")}


# --- people and unified search (pack "people") -----------------------------------------


async def people_find(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    q = str(a.get("query") or "").strip()[:100].replace('"', " ")
    if len(q) < 2:
        raise OpError("query must have at least 2 characters")
    found: dict[str, dict[str, Any]] = {}
    for url, headers in (
        (f'/me/people?$search="{quote(q, safe="")}"&$top=10', None),
        (f'/users?$search="displayName:{quote(q, safe="")}" OR "mail:{quote(q, safe="")}"&$top=10'
         "&$select=id,displayName,mail,jobTitle,department", {"ConsistencyLevel": "eventual"}),
    ):
        try:
            data = await _get(graph, url.replace(" ", "%20"), headers)
        except OpError:
            continue  # the other source may still answer
        for p in data.get("value", []):
            email = str(p.get("mail") or ((p.get("scoredEmailAddresses") or [{}])[0].get("address")) or "").lower()
            if email and email not in found:
                found[email] = {"name": p.get("displayName"), "email": email,
                                "title": p.get("jobTitle"), "department": p.get("department")}
    return {"people": list(found.values())[:15]}


async def search_all(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    q = str(a.get("query") or "").strip()[:300]
    if not q:
        raise OpError("query is required")
    kinds = a["kinds"] if "kinds" in a else ["mail", "files"]
    types = {"mail": "message", "files": "driveItem"}
    if not isinstance(kinds, list) or not kinds or not all(k in types for k in kinds):
        raise OpError("kinds must be a list with mail and/or files")
    size = _limit(a.get("limit"), 8, 15)
    body = {"requests": [{"entityTypes": [types[k]], "query": {"queryString": q}, "from": 0, "size": size}
                         for k in dict.fromkeys(kinds)]}
    resp = await graph.request("POST", "/search/query", json=body, retry_429=True)
    _check(resp.status_code)
    out: dict[str, list[dict[str, Any]]] = {"mail": [], "files": []}
    for kind, r in zip(dict.fromkeys(kinds), (resp.json() or {}).get("value", []), strict=False):
        for cont in r.get("hitsContainers", []):
            for hit in cont.get("hits", []):
                res = hit.get("resource") or {}
                if kind == "mail":
                    out["mail"].append({"id": res.get("id"), "subject": res.get("subject"),
                                        "from": _addr(res.get("from")), "received": res.get("receivedDateTime"),
                                        "summary": _text(hit.get("summary"), 300)[0], "link": res.get("webLink")})
                else:
                    ref = res.get("parentReference") or {}
                    out["files"].append({"name": res.get("name"), "item_id": res.get("id"), "drive_id": ref.get("driveId"),
                                         "link": res.get("webUrl"), "summary": _text(hit.get("summary"), 300)[0]})
    return out


# --- tasks: To Do and Planner (pack "tasks") ----------------------------------------------


def _todo_task(t: dict[str, Any]) -> dict[str, Any]:
    return {"id": t.get("id"), "title": t.get("title"), "status": t.get("status"),
            "importance": t.get("importance"), "due": (t.get("dueDateTime") or {}).get("dateTime"),
            "notes": _text((t.get("body") or {}).get("content"), 500)[0]}


async def todo_lists(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, "/me/todo/lists?$top=50")
    return {"lists": [{"list_id": x.get("id"), "name": x.get("displayName")} for x in data.get("value", [])]}


async def todo_tasks(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    flt = "" if a.get("include_completed") else "&$filter=" + quote("status ne 'completed'", safe="")
    data = await _get(graph, f"/me/todo/lists/{_id(a.get('list_id'), 'list_id')}/tasks?$top={_limit(a.get('limit'), 25, 100)}{flt}")
    return {"tasks": [_todo_task(t) for t in data.get("value", [])]}


async def todo_task_get(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    t = await _get(graph, f"/me/todo/lists/{_id(a.get('list_id'), 'list_id')}/tasks/{_id(a.get('task_id'), 'task_id')}")
    return {"task": _todo_task(t)}


def _todo_body(a: dict[str, Any], *, creating: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "title" in a:
        title = str(a["title"] or "").strip()[:255]
        if not title:
            raise OpError("title cannot be empty")
        out["title"] = title
    if creating and "title" not in out:
        raise OpError("title is required")
    if a.get("notes") is not None:
        out["body"] = {"contentType": "text", "content": str(a["notes"])[:10_000]}
    if a.get("due"):
        out["dueDateTime"] = {"dateTime": str(a["due"])[:40], "timeZone": str(a.get("timezone") or "UTC")[:64]}
    if a.get("importance") is not None:
        if a["importance"] not in ("low", "normal", "high"):
            raise OpError("importance must be low|normal|high")
        out["importance"] = a["importance"]
    if a.get("status") is not None:
        if a["status"] not in ("notStarted", "inProgress", "completed"):
            raise OpError("status must be notStarted|inProgress|completed")
        out["status"] = a["status"]
    if not out:
        raise OpError("nothing to change")
    return out


async def _write(graph: GraphClient, method: str, url: str, body: Any, headers: dict[str, str] | None = None) -> dict[str, Any]:
    resp = await graph.request(method, url, json=body, headers=headers)  # writes are never retried blindly
    _check(resp.status_code)
    try:
        data = resp.json() if resp.content else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


async def todo_create(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    t = await _write(graph, "POST", f"/me/todo/lists/{_id(a.get('list_id'), 'list_id')}/tasks", _todo_body(a, creating=True))
    return {"task_id": t.get("id")}


async def todo_update(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    body = _todo_body({k: v for k, v in a.items() if k not in ("list_id", "task_id")}, creating=False)
    await _write(graph, "PATCH", f"/me/todo/lists/{_id(a.get('list_id'), 'list_id')}/tasks/{_id(a.get('task_id'), 'task_id')}", body)
    return {"task_id": a.get("task_id"), "updated": sorted(body)}


# Graph priorities are 0-10; these are the four the Planner UI shows
_PRIORITY = {"urgent": 1, "important": 3, "medium": 5, "low": 9}
_PROGRESS = {"not_started": 0, "in_progress": 50, "completed": 100}


def _priority_label(value: Any) -> str | None:
    if not isinstance(value, int):
        return None
    return "urgent" if value <= 1 else "important" if value <= 4 else "medium" if value <= 7 else "low"


def _planner_task(t: dict[str, Any]) -> dict[str, Any]:
    return {"id": t.get("id"), "title": t.get("title"), "percent_complete": t.get("percentComplete"),
            "due": t.get("dueDateTime"), "start": t.get("startDateTime"), "plan_id": t.get("planId"),
            "bucket_id": t.get("bucketId"), "priority": _priority_label(t.get("priority")),
            "assignee_ids": list(t.get("assignments") or {})}


def _planner_date(value: Any, field: str) -> str:
    """Planner wants an offset. A bare date is noon UTC, so it stays the same day in the Americas."""
    raw = str(value or "").strip()
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise OpError(f"{field} must be an ISO 8601 date or date-time") from None
    if len(raw) == 10:
        parsed = parsed.replace(hour=12)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.isoformat().replace("+00:00", "Z")


def _priority(value: Any) -> int:
    if value not in _PRIORITY:
        raise OpError(f"priority must be one of {', '.join(_PRIORITY)}")
    return _PRIORITY[value]


async def _user_ids(graph: GraphClient, a: dict[str, Any], field: str) -> list[str]:
    who = _emails(a.get(field), field)
    if len(who) > 10:
        raise OpError(f"{field}: at most 10 people")
    out = []
    for address in who:
        resp = await graph.request("GET", f"/users/{quote(address, safe='')}?$select=id", retry_429=True)
        if resp.status_code == 404:
            raise OpError(f"no user in the organization with the e-mail {address}", 404)
        _check(resp.status_code, resp)
        out.append(_id(resp.json().get("id"), field))
    return out


def _assignment() -> dict[str, str]:
    return {"@odata.type": "#microsoft.graph.plannerAssignment", "orderHint": " !"}


async def _patch_versioned(graph: GraphClient, url: str, body: dict[str, Any], etag: Any) -> None:
    """PATCH with If-Match, never retried."""
    if not etag:
        raise OpError("could not read the task version", 502)
    resp = await graph.request("PATCH", url, json=body, headers={"If-Match": str(etag)})
    if resp.status_code in (409, 412):
        raise OpError("the task changed meanwhile (nothing was written); read it again", 409)
    _check(resp.status_code, resp)


async def planner_buckets(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, f"/planner/plans/{_id(a.get('plan_id'), 'plan_id')}/buckets")
    return {"buckets": [{"bucket_id": b.get("id"), "name": b.get("name")} for b in data.get("value", [])]}


async def planner_details(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    tid = _id(a.get("task_id"), "task_id")
    task = _planner_task(await _get(graph, f"/planner/tasks/{tid}"))
    details = await _get(graph, f"/planner/tasks/{tid}/details")
    ids = task["assignee_ids"][:20]
    people = await _batch(graph, [{"method": "GET", "url": f"/users/{quote(i, safe='')}?$select=displayName,mail"}
                                  for i in ids]) if ids else []
    return {
        "task": task,
        # names are best effort: without User.ReadBasic.All only the ids come back
        "assignees": [{"id": i, "name": b.get("displayName") if 200 <= st < 300 else None,
                       "email": b.get("mail") if 200 <= st < 300 else None}
                      for i, (st, b) in zip(ids, people, strict=True)],
        "description": _text(details.get("description"), 10_000)[0],
        "checklist": [{"item_id": k, "title": v.get("title"), "checked": bool(v.get("isChecked"))}
                      for k, v in (details.get("checklist") or {}).items()],
    }


async def planner_plans(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, "/me/planner/plans?$top=50")
    return {"plans": [{"plan_id": p.get("id"), "title": p.get("title")} for p in data.get("value", [])]}


async def planner_tasks(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    where = f"/planner/plans/{_id(a.get('plan_id'), 'plan_id')}/tasks" if a.get("plan_id") else "/me/planner/tasks"
    data = await _get(graph, f"{where}?$top={_limit(a.get('limit'), 25, 100)}")
    tasks = [_planner_task(t) for t in data.get("value", [])]
    if not a.get("include_completed"):
        tasks = [t for t in tasks if (t["percent_complete"] or 0) < 100]
    return {"tasks": tasks}


async def planner_task_get(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    return {"task": _planner_task(await _get(graph, f"/planner/tasks/{_id(a.get('task_id'), 'task_id')}"))}


async def planner_create(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    title = str(a.get("title") or "").strip()[:255]
    if not title:
        raise OpError("title is required")
    body: dict[str, Any] = {"planId": str(_id(a.get("plan_id"), "plan_id")), "title": title}
    if a.get("bucket_id"):
        body["bucketId"] = str(_id(a["bucket_id"], "bucket_id"))
    if a.get("due"):
        body["dueDateTime"] = _planner_date(a["due"], "due")
    if a.get("priority") is not None:
        body["priority"] = _priority(a["priority"])
    assignees = await _user_ids(graph, a, "assignees")
    if assignees:
        body["assignments"] = {u: _assignment() for u in assignees}
    t = await _write(graph, "POST", "/planner/tasks", body)
    return {"task_id": t.get("id")}


async def planner_complete(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    tid = _id(a.get("task_id"), "task_id")
    cur = await _get(graph, f"/planner/tasks/{tid}")
    etag = str(cur.get("@odata.etag") or "")
    if not etag:
        raise OpError("could not read the task version", 502)
    await _write(graph, "PATCH", f"/planner/tasks/{tid}", {"percentComplete": 100}, {"If-Match": etag})
    return {"task_id": a.get("task_id"), "completed": True}


async def planner_update(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    tid = _id(a.get("task_id"), "task_id")
    body: dict[str, Any] = {}
    if a.get("title") is not None:
        title = str(a["title"]).strip()[:255]
        if not title:
            raise OpError("title cannot be empty")
        body["title"] = title
    for key, name in (("due", "dueDateTime"), ("start", "startDateTime")):
        if a.get(key):
            body[name] = _planner_date(a[key], key)
    if a.get("priority") is not None:
        body["priority"] = _priority(a["priority"])
    if a.get("progress") is not None:
        if a["progress"] not in _PROGRESS:
            raise OpError(f"progress must be one of {', '.join(_PROGRESS)}")
        body["percentComplete"] = _PROGRESS[a["progress"]]
    if a.get("bucket_id"):
        body["bucketId"] = str(_id(a["bucket_id"], "bucket_id"))
    add, remove = await _user_ids(graph, a, "assign"), await _user_ids(graph, a, "unassign")
    if set(add) & set(remove):
        raise OpError("the same person is in assign and unassign")
    if add or remove:
        body["assignments"] = {**{u: _assignment() for u in add}, **{u: None for u in remove}}
    if not body:
        raise OpError("nothing to change")
    cur = await _get(graph, f"/planner/tasks/{tid}")
    await _patch_versioned(graph, f"/planner/tasks/{tid}", body, cur.get("@odata.etag"))
    return {"task_id": a.get("task_id"), "updated": sorted(body)}


def _checklist_titles(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 20 or not all(
            isinstance(x, str) and 1 <= len(x.strip()) <= 100 for x in value):
        raise OpError("checklist_add must be up to 20 texts of up to 100 characters")
    return [x.strip() for x in value]


async def planner_details_update(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    tid = _id(a.get("task_id"), "task_id")
    body: dict[str, Any] = {}
    description = a.get("description")
    if description is not None:
        if len(str(description)) > 10_000:
            raise OpError("description is too long (10000 characters max)")
        body["description"] = str(description)
    kind = {"@odata.type": "#microsoft.graph.plannerChecklistItem"}
    checklist: dict[str, Any] = {
        str(uuid.uuid4()): {**kind, "title": title, "isChecked": False}
        for title in _checklist_titles(a.get("checklist_add"))}
    marks: dict[str, bool | None] = {}
    for field, state in (("checklist_check", True), ("checklist_uncheck", False), ("checklist_remove", None)):
        value = a.get(field) or []
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise OpError(f"{field} must be a list of item ids")
        for item in value:
            if item in marks and marks[item] is not state:
                raise OpError("the same checklist item is in two lists")
            marks[item] = state
    if not body and not checklist and not marks:
        raise OpError("nothing to change")
    cur = await _get(graph, f"/planner/tasks/{tid}/details")
    if set(marks) - set(cur.get("checklist") or {}):
        raise OpError("checklist item not found; read the task again", 404)
    checklist |= {item: None if state is None else {**kind, "isChecked": state} for item, state in marks.items()}
    if checklist:
        body["checklist"] = checklist
    await _patch_versioned(graph, f"/planner/tasks/{tid}/details", body, cur.get("@odata.etag"))
    return {"task_id": a.get("task_id"), "updated": sorted(body)}


# --- online meetings and transcripts (pack "meetings") -----------------------------------------

_VOICE_RE = re.compile(r"<v\s+([^>]*)>(.*?)(?:</v>|$)")


def _vtt_text(vtt: str) -> str:
    lines: list[str] = []
    for raw in vtt.splitlines():
        line = raw.strip()
        if not line or line == "WEBVTT" or "-->" in line or line.isdigit() or line.startswith(("NOTE", "STYLE")):
            continue
        m = _VOICE_RE.search(line)
        lines.append(f"{m.group(1).strip()}: {m.group(2).strip()}" if m else re.sub(r"<[^>]+>", "", line))
    return "\n".join(lines)


async def meetings_list(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    start = str(a.get("start") or (now - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    end = str(a.get("end") or now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    data = await _get(
        graph,
        f"/me/calendarView?startDateTime={quote(start, safe='')}&endDateTime={quote(end, safe='')}"
        "&$select=id,subject,start,end,organizer,isOnlineMeeting,isCancelled&$orderby=start/dateTime desc&$top=100"
        .replace(" ", "%20"), {"Prefer": 'outlook.timezone="UTC"'},
    )
    rows = [e for e in data.get("value", []) if e.get("isOnlineMeeting") and not e.get("isCancelled")]
    return {"meetings": [{"event_id": e.get("id"), "subject": e.get("subject"),
                          "start": (e.get("start") or {}).get("dateTime"), "end": (e.get("end") or {}).get("dateTime"),
                          "organizer": _addr(e.get("organizer"))} for e in rows[:_limit(a.get("limit"), 20, 50)]]}


async def meetings_transcript(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    ev = await _get(graph, f"/me/events/{_id(a.get('event_id'), 'event_id')}?$select=subject,onlineMeeting,isOnlineMeeting")
    join = str((ev.get("onlineMeeting") or {}).get("joinUrl") or "")
    if not ev.get("isOnlineMeeting") or not join.startswith("https://"):
        raise OpError("that event is not an online meeting")
    flt = quote(f"JoinWebUrl eq '{join.replace(chr(39), chr(39) * 2)}'", safe="")
    meetings = (await _get(graph, f"/me/onlineMeetings?$filter={flt}")).get("value", [])
    if not meetings:
        raise OpError("online meeting not found (only the organizer's meetings expose transcripts)", 404)
    mid = _id(meetings[0].get("id"), "meeting")
    ts = (await _get(graph, f"/me/onlineMeetings/{mid}/transcripts")).get("value", [])
    if not ts:
        raise OpError("this meeting has no transcript (was transcription on?)", 404)
    latest = max(ts, key=lambda t: str(t.get("createdDateTime") or ""))
    try:
        raw = await graph.download(
            f"/me/onlineMeetings/{mid}/transcripts/{_id(latest.get('id'), 'transcript')}/content?$format=text/vtt",
            8 * 1_048_576)
    except GraphError as exc:
        _check(exc.status or 502)
        raise OpError("could not download the transcript", 502) from exc
    text = _vtt_text(raw.decode("utf-8", "replace"))
    try:
        offset = max(0, int(a.get("offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    page = text[offset:offset + 24_000]
    nxt = offset + 24_000
    return {"subject": ev.get("subject"), "text": page, "total_chars": len(text),
            "next_offset": nxt if nxt < len(text) else None}


READ_OPS = {
    "mail_brief": mail_brief, "mailbox_auto_reply_get": mailbox_auto_reply_get, "mail_rules": mail_rules,
    "cal_find_times": cal_find_times, "cal_free_busy": cal_free_busy,
    "people_find": people_find, "search_all": search_all,
    "todo_lists": todo_lists, "todo_tasks": todo_tasks, "todo_task_get": todo_task_get,
    "planner_plans": planner_plans, "planner_tasks": planner_tasks, "planner_task_get": planner_task_get,
    "planner_buckets": planner_buckets, "planner_details": planner_details,
    "meetings_list": meetings_list, "meetings_transcript": meetings_transcript,
}
WRITE_OPS = {
    "mail_mark_read": mail_mark_read, "mail_flag": mail_flag, "mail_categorize": mail_categorize,
    "mail_move": mail_move, "mail_delete": mail_delete, "mailbox_auto_reply_set": mailbox_auto_reply_set,
    "mail_importance": mail_importance, "mail_folder_create": mail_folder_create,
    "mail_rule_create": mail_rule_create, "mail_rule_delete": mail_rule_delete,
    "cal_respond": cal_respond,
    "todo_create": todo_create, "todo_update": todo_update,
    "planner_create": planner_create, "planner_complete": planner_complete,
    "planner_update": planner_update, "planner_details_update": planner_details_update,
}
WRITE_SCOPES = {
    **{op: "Mail.ReadWrite" for op in ("mail_mark_read", "mail_flag", "mail_categorize", "mail_move", "mail_delete",
                                  "mail_importance", "mail_folder_create")},
    **{op: "MailboxSettings.ReadWrite" for op in ("mail_rule_create", "mail_rule_delete")},
    "mailbox_auto_reply_set": "MailboxSettings.ReadWrite", "cal_respond": "Calendars.ReadWrite",
    **{op: "Tasks.ReadWrite" for op in ("todo_create", "todo_update", "planner_create", "planner_complete",
                                       "planner_update", "planner_details_update")},
}
OP_PACKS = {
    **{op: "mailbox" for op in ("mailbox_auto_reply_get", "mailbox_auto_reply_set",
                                "mail_rules", "mail_rule_create", "mail_rule_delete")},
    **{op: "people" for op in ("cal_find_times", "cal_free_busy", "people_find")},
    **{op: "tasks" for op in ("todo_lists", "todo_tasks", "todo_task_get", "todo_create", "todo_update",
                              "planner_plans", "planner_tasks", "planner_task_get", "planner_create", "planner_complete",
                              "planner_buckets", "planner_details", "planner_update", "planner_details_update")},
    **{op: "meetings" for op in ("meetings_list", "meetings_transcript")},
}
