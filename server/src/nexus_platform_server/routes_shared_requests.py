# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Access requests for shared folders + the user's inbox.

A user without access asks by folder NAME. The answer is identical whether or not the
folder exists (nothing leaks); only when it exists are the owner/managers notified.
A manager approves (choosing the role) or denies; the requester is notified. Approval
creates a user grant and pushes the new mounts live.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import shared_folders as SF
from .errors import ApiProblem
from .notices import announce_gone
from .notify import notify
from .routes_shared import _ctx, _push

router = APIRouter(prefix="/api/shared-access-requests")
inbox_router = APIRouter(prefix="/api/inbox")
assignable_router = APIRouter(prefix="/api/shared-assignable")
internal_router = APIRouter(prefix="/internal/shared")

MAX_PENDING_PER_USER = 20
UNIFORM = {"ok": True, "status": "requested",
           "message": "If that shared folder exists, its owner was notified and can grant access."}


class RequestPayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    role: str = "editor"
    note: str = Field(default="", max_length=500)


class DecidePayload(BaseModel):
    approve: bool
    role: str | None = None


async def _file_request(platform: Any, user: dict[str, Any], name: str, role: str, note: str) -> dict[str, Any]:
    if role not in SF.ROLES:
        raise ApiProblem(422, "invalid role", code="invalid_role")
    store = platform.store
    folder = store.find_shared_folder_by_name(name.strip())
    if folder is None:
        return UNIFORM
    current = store.shared_role_for_user(folder, user)
    if current and SF.ROLE_RANK[current] >= SF.ROLE_RANK[role]:
        return {"ok": True, "status": "already_has_access", "role": current}
    if store.count_pending_requests(str(user["id"])) >= MAX_PENDING_PER_USER:
        raise ApiProblem(429, "too many pending requests", code="too_many_requests")
    req_id = uuid.uuid4().hex
    if not store.create_access_request(req_id, folder["id"], str(user["id"]), role, note):
        return UNIFORM  # a request is already waiting; do not re-notify
    store.insert_shared_audit(actor=str(user["id"]), folder_id=folder["id"], action="access_requested",
                              detail={"role": role, "request_id": req_id})
    for manager_id in store.folder_managers(folder):
        await notify(
            platform, manager_id, kind="shared_access_request",
            title=f"{user['email']} asks for {role} access to \"{folder['name']}\"",
            body=note, ref={"request_id": req_id, "folder_id": folder["id"]}, actor_id=str(user["id"]),
        )
    return UNIFORM


@router.post("")
async def request_access(payload: RequestPayload, request: Request) -> Any:
    platform, user = _ctx(request)
    return await _file_request(platform, user, payload.name, payload.role, payload.note)


def _managed_folder_ids(platform: Any, user: dict[str, Any]) -> list[str]:
    if user.get("role") == "master":
        return [f["id"] for f in platform.store.list_shared_folders()]
    return [f["id"] for f in platform.store.shared_folders_for_user(user) if f["role"] == "manager"]


def _view(platform: Any, r: dict[str, Any]) -> dict[str, Any]:
    folder = platform.store.get_shared_folder(r["folder_id"]) or {}
    requester = platform.store.get_user(r["requester_id"]) or {}
    return {**r, "folder_name": folder.get("name", ""), "requester_email": requester.get("email", "")}


@router.get("")
def list_requests(request: Request, scope: str = "incoming", status: str = "pending") -> list[dict[str, Any]]:
    platform, user = _ctx(request)
    st = status if status in ("pending", "approved", "denied") else None
    if scope == "mine":
        rows = platform.store.list_access_requests(requester_id=str(user["id"]), status=st)
    else:
        rows = platform.store.list_access_requests(folder_ids=_managed_folder_ids(platform, user), status=st)
    return [_view(platform, r) for r in rows]


@router.post("/{req_id}/decide")
async def decide(req_id: str, payload: DecidePayload, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    store = platform.store
    req = store.get_access_request(req_id)
    folder = store.get_shared_folder(req["folder_id"]) if req else None
    if req is None or folder is None or req["folder_id"] not in _managed_folder_ids(platform, user):
        raise ApiProblem(404, "not found", code="not_found")
    role = payload.role or req["role"]
    if payload.approve and role not in SF.ROLES:
        raise ApiProblem(422, "invalid role", code="invalid_role")
    status = "approved" if payload.approve else "denied"
    if not store.decide_access_request(req_id, status, str(user["id"]), role if payload.approve else ""):
        raise ApiProblem(409, "already decided", code="already_decided")
    asked = store.inbox_request_recipients(req_id)
    store.inbox_mark_request_read(req_id)
    for manager_id, nid in asked:
        await announce_gone(platform, manager_id, [nid])
    if payload.approve:
        current = store.shared_role_for_user(folder, store.get_user(req["requester_id"]) or {"id": req["requester_id"]})
        if not current or SF.ROLE_RANK[current] < SF.ROLE_RANK[role]:
            store.put_shared_grant(folder["id"], "user", req["requester_id"], role, str(user["id"]))
    store.insert_shared_audit(actor=str(user["id"]), folder_id=folder["id"], action=f"access_{status}",
                              detail={"request_id": req_id, "requester": req["requester_id"], "role": role})
    await notify(
        platform, req["requester_id"], kind="shared_access_decision",
        title=(f"Access to \"{folder['name']}\" granted as {role}" if payload.approve
               else f"Access to \"{folder['name']}\" was denied"),
        ref={"request_id": req_id, "folder_id": folder["id"], "status": status}, actor_id=str(user["id"]),
    )
    if payload.approve:
        await _push(platform)
    return {"ok": True, "status": status, "role": role if payload.approve else None}


# --- inbox -------------------------------------------------------------------


class ReadPayload(BaseModel):
    ids: list[int] | None = None  # None = everything
    session_id: str = ""  # everything about one chat (opening it reads it)


@inbox_router.get("")
def list_inbox(
    request: Request, unread: bool = False, limit: int = 50,
    before_id: int | None = None, kind: str = "", q: str = "",
) -> dict[str, Any]:
    platform, user = _ctx(request)
    uid = str(user["id"])
    kinds = [k for k in kind.split(",") if k][:20]
    return {"unread": platform.store.inbox_unread_count(uid),
            "items": platform.store.inbox_list(
                uid, unread_only=unread, limit=limit, before_id=before_id, kinds=kinds, q=q[:100])}


@inbox_router.post("/read")
async def mark_read(payload: ReadPayload, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    uid = str(user["id"])
    ids = payload.ids
    if payload.session_id:
        ids = platform.store.inbox_unread_ids(uid, session_id=payload.session_id[:80])
    gone = ids if ids is not None else platform.store.inbox_unread_ids(uid)
    marked = platform.store.inbox_mark_read(uid, ids)
    if marked:
        await announce_gone(platform, uid, gone)
    return {"ok": True, "marked": marked}


@inbox_router.post("/unread")
def mark_unread(payload: ReadPayload, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    return {"ok": True, "marked": platform.store.inbox_mark_unread(str(user["id"]), payload.ids or [])}


# --- assignee picker (who can be given a card / event in this file) ----------------

ASSIGNABLE_LIMIT = 20


@assignable_router.get("")
def assignable(request: Request, path: str = "", q: str = "", limit: int = ASSIGNABLE_LIMIT) -> dict[str, Any]:
    """People who can be assigned an item living at ``path``: the same rule ``_assess`` enforces
    on write (active user with editor+ on the shared folder), so the picker never offers someone
    the save would refuse. A private file (or a folder the caller cannot see) offers only the
    caller; nothing about other members leaks to non-members."""
    platform, user = _ctx(request)
    store = platform.store
    me = {"email": str(user["email"]), "display_name": str(user["email"]).split("@")[0], "role": "self"}
    name = _shared_name(path[:500])
    folder = store.find_shared_folder_by_name(name) if name else None
    my_role = store.shared_role_for_user(folder, user) if folder else None
    needle = q.strip().lower()[:64]
    cap = max(1, min(int(limit), ASSIGNABLE_LIMIT))
    out = [me] if not needle or needle in me["email"].lower() else []
    if folder is not None and my_role is not None:
        for u in store.list_users():
            if len(out) >= cap:
                break
            if u.get("status") != "active" or str(u["id"]) == str(user["id"]):
                continue
            if needle and needle not in str(u["email"]).lower():
                continue
            role = store.shared_role_for_user(folder, u)
            if role and SF.ROLE_RANK[role] >= SF.ROLE_RANK["editor"]:
                out.append({"email": str(u["email"]), "display_name": str(u["email"]).split("@")[0], "role": role})
    return {"users": out[:cap], "shared": folder is not None and my_role is not None}


# --- worker (ephemeral instance token) ---------------------------------------


def _worker_ctx(request: Request) -> tuple[Any, dict[str, Any]] | JSONResponse:
    from .llm_proxy import _instance_handle

    handle, error = _instance_handle(request)
    if error is not None:
        return error
    platform = request.app.state.platform
    user = platform.store.get_user(handle.user_id)
    if not user or user["status"] != "active":
        return JSONResponse({"ok": False, "error": "unavailable"}, status_code=403)
    return platform, user


@internal_router.post("/list")
def internal_list(request: Request) -> Any:
    got = _worker_ctx(request)
    if isinstance(got, JSONResponse):
        return got
    platform, user = got
    return {"ok": True, "folders": [
        {"name": f["name"], "role": f["role"], "path": f"Shared/{f['name']}"}
        for f in platform.store.shared_folders_for_user(user)]}


@internal_router.post("/request-access")
async def internal_request_access(payload: RequestPayload, request: Request) -> Any:
    got = _worker_ctx(request)
    if isinstance(got, JSONResponse):
        return got
    platform, user = got
    try:
        return await _file_request(platform, user, payload.name, payload.role, payload.note)
    except ApiProblem as exc:
        return JSONResponse({"ok": False, "error": str(exc.detail)}, status_code=exc.status_code)


# --- assignments (kanban cards / calendar events) -------------------------------


class AssignPayload(BaseModel):
    kind: str
    path: str = Field(max_length=500)
    item_id: str = Field(default="", max_length=100)
    title: str = Field(default="", max_length=300)
    assignees: list[str] = Field(max_length=20)
    dry_run: bool = True
    due: str | None = None
    grant: bool = False
    # "assigned" (default), "completed" or "comment": the last two only inform people,
    # they never grant access nor block on a failing verdict.
    event: str = Field(default="assigned", max_length=20)
    body: str = Field(default="", max_length=4000)
    author: str = Field(default="", max_length=200)


def _shared_name(path: str) -> str | None:
    parts = path.lstrip("/").split("/")
    return parts[1] if len(parts) >= 3 and parts[0] == "Shared" else None


def _assess(platform: Any, assigner: dict[str, Any], payload: AssignPayload) -> list[dict[str, Any]]:
    """One verdict per assignee: ok | self | unknown_user | not_shared | no_access."""
    store = platform.store
    name = _shared_name(payload.path)
    folder = store.find_shared_folder_by_name(name) if name else None
    arole = store.shared_role_for_user(folder, assigner) if folder else None
    can_grant = bool(folder) and SF.can_manage(folder, assigner, arole)
    out: list[dict[str, Any]] = []
    for email in payload.assignees[:20]:
        email = email.strip().lower()
        target = next((u for u in store.list_users() if str(u["email"]).lower() == email), None)
        if target is None or target.get("status") != "active":
            out.append({"email": email, "status": "unknown_user",
                        "message": f"{email} is not an active user of this platform"})
        elif str(target["id"]) == str(assigner["id"]):
            out.append({"email": email, "status": "self"})
        elif folder is None:
            out.append({"email": email, "status": "not_shared",
                        "message": f"{payload.path} is private to you; move it into a shared folder "
                                   f"(Shared/<name>/) before assigning it to {email}"})
        else:
            role = store.shared_role_for_user(folder, target)
            if role and SF.ROLE_RANK[role] >= SF.ROLE_RANK["editor"]:
                out.append({"email": email, "status": "ok", "user_id": str(target["id"]), "folder_id": folder["id"]})
            elif can_grant and payload.grant:
                out.append({"email": email, "status": "ok", "user_id": str(target["id"]),
                            "folder_id": folder["id"], "will_grant": True})
            else:
                hint = ("pass grant_access=true to give them editor access" if can_grant
                        else "ask a manager of the folder to grant access")
                out.append({"email": email, "status": "no_access",
                            "message": f"{email} cannot edit shared folder \"{folder['name']}\"; {hint}"})
    return out


async def _notify_comment(platform: Any, user: dict[str, Any], payload: AssignPayload) -> dict[str, Any]:
    """Anyone who can read the shared folder may be told; a private file notifies nobody."""
    store = platform.store
    name = _shared_name(payload.path)
    folder = store.find_shared_folder_by_name(name) if name else None
    if folder is None or not store.shared_role_for_user(folder, user):
        return {"ok": True, "dry_run": False, "results": []}
    wanted = {e.strip().lower() for e in payload.assignees}
    # An agent or bot writes in the name of its owner; say so.
    who = user["email"] if "@" in payload.author else f"{user['email']}'s assistant"
    results = []
    for target in store.list_users():
        uid = str(target["id"])
        if (str(target["email"]).lower() not in wanted or uid == str(user["id"])
                or target.get("status") != "active" or not store.shared_role_for_user(folder, target)):
            continue
        await notify(
            platform, uid, kind="comment",
            title=f"{who} commented on: {payload.title or payload.item_id}", body=payload.body[:500],
            ref={"item_kind": payload.kind, "path": payload.path, "item_id": payload.item_id,
                 "folder_id": folder["id"]},
            actor_id=str(user["id"]),
        )
        results.append({"email": target["email"], "status": "ok", "user_id": uid})
    return {"ok": True, "dry_run": False, "results": results}


@internal_router.post("/assign")
async def internal_assign(payload: AssignPayload, request: Request) -> Any:
    got = _worker_ctx(request)
    if isinstance(got, JSONResponse):
        return got
    platform, user = got
    if payload.kind not in ("kanban_card", "calendar_event"):
        return JSONResponse({"ok": False, "error": "invalid kind"}, status_code=422)
    if payload.event not in ("assigned", "completed", "comment"):
        return JSONResponse({"ok": False, "error": "invalid event"}, status_code=422)
    if payload.event == "comment":
        return await _notify_comment(platform, user, payload)
    results = _assess(platform, user, payload)
    if payload.event == "completed":
        label = "card" if payload.kind == "kanban_card" else "event"
        for r in results:
            if r["status"] != "ok":
                continue
            await notify(
                platform, r["user_id"], kind="completion",
                title=f"{user['email']} completed a {label}: {payload.title or payload.item_id}",
                ref={"item_kind": payload.kind, "path": payload.path, "item_id": payload.item_id,
                     "due": payload.due, "folder_id": r.get("folder_id")},
                actor_id=str(user["id"]),
            )
        return {"ok": True, "dry_run": False, "results": results}
    if payload.dry_run or any(r["status"] not in ("ok", "self") for r in results):
        return {"ok": True, "dry_run": payload.dry_run, "results": results}
    folder = platform.store.get_shared_folder(next((r["folder_id"] for r in results if "folder_id" in r), ""))
    label = "card" if payload.kind == "kanban_card" else "event"
    changed = False
    for r in results:
        if r["status"] != "ok":
            continue
        if r.get("will_grant") and folder:
            platform.store.put_shared_grant(folder["id"], "user", r["user_id"], "editor", str(user["id"]))
            platform.store.insert_shared_audit(
                actor=str(user["id"]), folder_id=folder["id"], action="grant_on_assign",
                detail={"user_id": r["user_id"], "role": "editor", "path": payload.path})
            changed = True
        await notify(
            platform, r["user_id"], kind="assignment",
            title=f"{user['email']} assigned you a {label}: {payload.title or payload.item_id}",
            ref={"item_kind": payload.kind, "path": payload.path, "item_id": payload.item_id,
                 "due": payload.due, "folder_id": r.get("folder_id")},
            actor_id=str(user["id"]),
        )
    if changed:
        await _push(platform)
    return {"ok": True, "dry_run": False, "results": results}
