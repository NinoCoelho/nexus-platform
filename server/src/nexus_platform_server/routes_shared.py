# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Shared folders: ``/api/shared-folders`` (any active user; ACL per folder).

Any user may create a folder (they become its owner/manager). Owner, a ``manager`` grant
or master can change grants and delete it. Everyone else gets a uniform 404 (no leak of
existence). Every mutation is audited (append-only) and pushes the new mounts to the
live workers.
"""

from __future__ import annotations

import json
import shutil
import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import shared_folders as SF
from .auth import Principal
from .errors import ApiProblem
from .notify import notify

router = APIRouter(prefix="/api/shared-folders")


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def _ctx(request: Request) -> tuple[Any, dict[str, Any]]:
    platform = request.app.state.platform
    user = platform.store.get_user(_principal(request).user_id)
    if user is None or user.get("status") != "active":
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return platform, user


def _visible(platform: Any, user: dict[str, Any], folder_id: str) -> tuple[dict[str, Any], str]:
    folder = platform.store.get_shared_folder(folder_id)
    role = platform.store.shared_role_for_user(folder, user) if folder else None
    if folder is None or (role is None and user.get("role") != "master"):
        raise ApiProblem(404, "not found", code="not_found")  # same answer for "missing" and "no access"
    return folder, role or "manager"


def _managed(platform: Any, user: dict[str, Any], folder_id: str) -> dict[str, Any]:
    folder, role = _visible(platform, user, folder_id)
    if not SF.can_manage(folder, user, role):
        raise ApiProblem(403, "managers only", code="not_manager")
    return folder


async def _push(platform: Any) -> None:
    resync = getattr(platform.supervisor, "resync_shared_mounts", None)
    if resync is not None:
        await resync()


class CreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class GrantPayload(BaseModel):
    subject_type: str
    subject_id: str = Field(min_length=1, max_length=128)
    role: str


def label_grants(platform: Any, grants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Adds a human ``label`` (e-mail, group name or "Everyone") so the UI never shows raw ids."""
    users = {str(u["id"]): str(u["email"]) for u in platform.store.list_users()}
    plans = {str(p["id"]): str(p["name"]) for p in platform.store.list_plans()}
    out = []
    for g in grants:
        t, sid = g["subject_type"], str(g["subject_id"])
        label = "" if t == "*" else (users.get(sid) if t == "user" else plans.get(sid)) or sid
        out.append({**g, "label": label})
    return out


def _members(platform: Any, subject_type: str, subject_id: str) -> list[dict[str, Any]]:
    """Active users a grant subject stands for."""
    users = [u for u in platform.store.list_users() if u.get("status") == "active"]
    if subject_type == "user":
        return [u for u in users if str(u["id"]) == subject_id]
    if subject_type == "group":
        return [u for u in users if str(u.get("plan_id") or "") == subject_id]
    return users


def _roles(platform: Any, folder: dict[str, Any], subject_type: str, subject_id: str) -> dict[str, str | None]:
    """Effective role of each member of a subject. Empty for "Everyone", which is never notified."""
    if subject_type == "*":
        return {}
    return {str(u["id"]): platform.store.shared_role_for_user(folder, u)
            for u in _members(platform, subject_type, subject_id)}


async def _notify_role_changes(
    platform: Any, folder: dict[str, Any], actor: dict[str, Any],
    subject_type: str, subject_id: str, before: dict[str, str | None],
) -> None:
    """Tell the people whose effective access really changed (another grant may cover them)."""
    name = folder["name"]
    for uid, role in _roles(platform, folder, subject_type, subject_id).items():
        old = before.get(uid)
        if uid == str(actor["id"]) or role == old:
            continue
        if role is None:
            change, title = "removed", f"{actor['email']} removed your access to \"{name}\""
        elif old is None:
            change, title = "granted", f"{actor['email']} gave you access to \"{name}\" as {role}"
        else:
            change, title = "changed", f"Your access to \"{name}\" is now {role}"
        await notify(platform, uid, kind="shared_access_change", title=title,
                     ref={"folder_id": folder["id"], "change": change, "role": role or ""},
                     actor_id=str(actor["id"]))


def _label_audit(platform: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Audit rows with e-mails and group names in place of ids (who did what to whom)."""
    users = {str(u["id"]): str(u["email"]) for u in platform.store.list_users()}
    out = []
    for r in rows:
        detail = json.loads(r.get("detail_json") or "{}")
        subject_type = str(detail.get("subject_type") or "")
        subject_id = str(detail.get("subject_id") or detail.get("user_id") or detail.get("requester") or "")
        if not subject_type and subject_id:
            subject_type = "user"
        subject = ""
        if subject_id and subject_type != "*":
            subject = label_grants(platform, [{"subject_type": subject_type, "subject_id": subject_id}])[0]["label"]
        out.append({
            "id": r["id"], "ts": r["ts"], "action": r["action"],
            "actor": users.get(str(r["actor"]), str(r["actor"])),
            "subject_type": subject_type, "subject": subject, "role": str(detail.get("role") or ""),
        })
    return out


def _owner_email(platform: Any, folder: dict[str, Any]) -> str:
    owner = platform.store.get_user(str(folder["owner_user_id"])) or {}
    return str(owner.get("email", ""))


@router.get("")
def list_folders(request: Request) -> list[dict[str, Any]]:
    platform, user = _ctx(request)
    return [
        {"id": f["id"], "name": f["name"], "role": f["role"], "owner_user_id": f["owner_user_id"],
         "owner_email": _owner_email(platform, f)}
        for f in platform.store.shared_folders_for_user(user)
    ]


@router.post("")
async def create_folder(payload: CreatePayload, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    name = payload.name.strip()
    if not SF.valid_name(name):
        raise ApiProblem(422, "invalid folder name", code="invalid_name")
    folder_id = uuid.uuid4().hex
    try:
        platform.store.create_shared_folder(folder_id, name, str(user["id"]))
    except Exception as exc:  # UNIQUE(name)
        raise ApiProblem(409, "a shared folder with this name already exists", code="name_taken") from exc
    SF.folder_dir(platform.config.data_dir, folder_id).mkdir(parents=True, exist_ok=True)
    platform.store.insert_shared_audit(
        actor=str(user["id"]), folder_id=folder_id, action="create", detail={"name": name},
    )
    await _push(platform)
    return {"id": folder_id, "name": name, "role": "manager", "owner_user_id": user["id"]}


@router.get("/{folder_id}")
def get_folder(folder_id: str, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    folder, role = _visible(platform, user, folder_id)
    out: dict[str, Any] = {
        "id": folder["id"], "name": folder["name"], "role": role,
        "owner_user_id": folder["owner_user_id"], "owner_email": _owner_email(platform, folder),
    }
    if SF.can_manage(folder, user, role):
        out["grants"] = label_grants(platform, platform.store.list_shared_grants(folder_id))
    return out


@router.put("/{folder_id}/grants")
async def put_grant(folder_id: str, payload: GrantPayload, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    folder = _managed(platform, user, folder_id)
    if payload.role not in SF.ROLES:
        raise ApiProblem(422, "invalid role", code="invalid_role")
    if not SF.valid_subject(platform.store, payload.subject_type, payload.subject_id):
        raise ApiProblem(422, "unknown subject", code="invalid_subject")
    if payload.subject_type == "user" and payload.subject_id == str(folder["owner_user_id"]):
        raise ApiProblem(422, "the owner is always manager", code="owner_grant")
    before = _roles(platform, folder, payload.subject_type, payload.subject_id)
    platform.store.put_shared_grant(
        folder_id, payload.subject_type, payload.subject_id, payload.role, str(user["id"]),
    )
    platform.store.insert_shared_audit(
        actor=str(user["id"]), folder_id=folder_id, action="grant",
        detail={"subject_type": payload.subject_type, "subject_id": payload.subject_id, "role": payload.role},
    )
    await _notify_role_changes(platform, folder, user, payload.subject_type, payload.subject_id, before)
    await _push(platform)
    return {"ok": True}


@router.delete("/{folder_id}/grants/{subject_type}/{subject_id}")
async def delete_grant(folder_id: str, subject_type: str, subject_id: str, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    folder = _managed(platform, user, folder_id)
    before = _roles(platform, folder, subject_type, subject_id)
    if not platform.store.delete_shared_grant(folder_id, subject_type, subject_id):
        raise ApiProblem(404, "not found", code="not_found")
    platform.store.insert_shared_audit(
        actor=str(user["id"]), folder_id=folder_id, action="revoke",
        detail={"subject_type": subject_type, "subject_id": subject_id},
    )
    await _notify_role_changes(platform, folder, user, subject_type, subject_id, before)
    await _push(platform)
    return {"ok": True}


@router.delete("/{folder_id}")
async def delete_folder(folder_id: str, request: Request, confirm: str = "") -> dict[str, Any]:
    """Owner or master only. Removes the files, so the exact name must be typed."""
    platform, user = _ctx(request)
    folder, _role = _visible(platform, user, folder_id)
    if user.get("role") != "master" and str(folder["owner_user_id"]) != str(user["id"]):
        raise ApiProblem(403, "owner only", code="not_owner")
    if confirm != folder["name"]:
        raise ApiProblem(422, "type the folder name to confirm", code="confirm_required")
    platform.store.insert_shared_audit(
        actor=str(user["id"]), folder_id=folder_id, action="delete_started", detail={"name": folder["name"]},
    )
    shutil.rmtree(SF.folder_dir(platform.config.data_dir, folder_id), ignore_errors=True)
    platform.store.delete_shared_folder(folder_id)
    platform.store.insert_shared_audit(
        actor=str(user["id"]), folder_id=folder_id, action="delete", detail={"name": folder["name"]},
    )
    await _push(platform)
    return {"ok": True}


@router.get("/{folder_id}/audit")
def folder_audit(folder_id: str, request: Request) -> list[dict[str, Any]]:
    platform, user = _ctx(request)
    _managed(platform, user, folder_id)
    return _label_audit(platform, platform.store.list_shared_audit(folder_id))
