# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skills shared at the source: ``/api/shared-skills`` (owner-managed, any active user).

The skill stays in its owner's home; grantees load it by reference (read-only, no clone).
Sharing also reads the skill's ``shared_folders`` manifest and reports (or, with
``grant_folders``, fixes) every grantee that could not reach those folders, so the runtime
access request becomes the exception.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import shared_folders as SF
from . import shared_skills as SS
from .errors import ApiProblem
from .notify import notify
from .routes_shared import _ctx, _members, label_grants

router = APIRouter(prefix="/api/shared-skills")


async def _push(platform: Any) -> None:
    resync = getattr(platform.supervisor, "resync_shared_skills", None)
    if resync is not None:
        await resync()
    resync_mounts = getattr(platform.supervisor, "resync_shared_mounts", None)
    if resync_mounts is not None:
        await resync_mounts()


class SharePayload(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class GrantPayload(BaseModel):
    subject_type: str
    subject_id: str = Field(min_length=1, max_length=128)
    grant_folders: bool = False


def _owned(platform: Any, user: dict[str, Any], skill_id: str) -> dict[str, Any]:
    skill = platform.store.get_shared_skill(skill_id)
    if skill is None or (str(skill["owner_user_id"]) != str(user["id"]) and user.get("role") != "master"):
        raise ApiProblem(404, "not found", code="not_found")
    return skill


def _check_folders(platform: Any, owner: dict[str, Any], skill: dict[str, Any], subject_type: str,
                   subject_id: str, fix: bool) -> list[dict[str, Any]]:
    """Which required folders some grantee cannot reach; optionally grant them (owner must manage)."""
    store = platform.store
    report: list[dict[str, Any]] = []
    for need in SS.required_folders(str(owner["home_path"]), skill["name"]):
        folder = store.find_shared_folder_by_name(need["name"])
        if folder is None:
            report.append({"folder": need["name"], "role_needed": need["role"], "status": "missing_folder",
                           "users": []})
            continue
        lacking = []
        for u in _members(platform, subject_type, subject_id):
            have = store.shared_role_for_user(folder, u)
            if not have or SF.ROLE_RANK[have] < SF.ROLE_RANK[need["role"]]:
                lacking.append(u)
        if not lacking:
            continue
        can = SF.can_manage(folder, owner, store.shared_role_for_user(folder, owner))
        granted = False
        if fix and can:
            store.put_shared_grant(folder["id"], subject_type if subject_type != "*" else "*",
                                   subject_id, need["role"], str(owner["id"]))
            store.insert_shared_audit(actor=str(owner["id"]), folder_id=folder["id"], action="grant_on_skill_share",
                                      detail={"skill": skill["name"], "subject_type": subject_type,
                                              "subject_id": subject_id, "role": need["role"]})
            granted = True
        report.append({"folder": folder["name"], "role_needed": need["role"],
                       "status": "granted" if granted else ("needs_manager" if not can else "needs_grant"),
                       "users": [u["email"] for u in lacking]})
    return report


@router.get("")
def list_skills(request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    store = platform.store
    mine = []
    for s in store.list_shared_skills(str(user["id"])):
        mine.append({"id": s["id"], "name": s["name"], "grants": label_grants(platform, store.list_shared_skill_grants(s["id"])),
                     "folders": SS.required_folders(str(user["home_path"]), s["name"])})
    with_me = []
    for s in store.shared_skills_for_user(user):
        owner = store.get_user(s["owner_user_id"]) or {}
        with_me.append({"name": s["name"], "owner": owner.get("email", "")})
    return {"mine": mine, "shared_with_me": with_me}


@router.post("")
async def share_skill(payload: SharePayload, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    name = payload.name.strip()
    if not SS.shareable(str(user["home_path"]), name):
        raise ApiProblem(422, "only your own custom skills can be shared", code="not_shareable")
    skill_id = uuid.uuid4().hex
    if not platform.store.create_shared_skill(skill_id, str(user["id"]), name):
        raise ApiProblem(409, "already shared", code="already_shared")
    return {"id": skill_id, "name": name}


@router.put("/{skill_id}/grants")
async def put_grant(skill_id: str, payload: GrantPayload, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    skill = _owned(platform, user, skill_id)
    owner = platform.store.get_user(skill["owner_user_id"]) or user
    if not SF.valid_subject(platform.store, payload.subject_type, payload.subject_id):
        raise ApiProblem(422, "unknown subject", code="invalid_subject")
    already = any(g["subject_type"] == payload.subject_type and str(g["subject_id"]) == payload.subject_id
                  for g in platform.store.list_shared_skill_grants(skill_id))
    platform.store.put_shared_skill_grant(skill_id, payload.subject_type, payload.subject_id, str(user["id"]))
    report = _check_folders(platform, owner, skill, payload.subject_type, payload.subject_id,
                            payload.grant_folders)
    # "Everyone" raises no notice: it would reach the whole organization at once.
    if payload.subject_type != "*" and not already:
        for member in _members(platform, payload.subject_type, payload.subject_id):
            if str(member["id"]) in (str(owner["id"]), str(user["id"])):
                continue
            await notify(platform, str(member["id"]), kind="skill_shared",
                         title=f"{owner['email']} shared the skill \"{skill['name']}\" with you",
                         ref={"skill": skill["name"]}, actor_id=str(user["id"]))
    await _push(platform)
    return {"ok": True, "folder_access": report}


@router.delete("/{skill_id}/grants/{subject_type}/{subject_id}")
async def delete_grant(skill_id: str, subject_type: str, subject_id: str, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    _owned(platform, user, skill_id)
    if not platform.store.delete_shared_skill_grant(skill_id, subject_type, subject_id):
        raise ApiProblem(404, "not found", code="not_found")
    await _push(platform)
    return {"ok": True}


@router.delete("/{skill_id}")
async def unshare(skill_id: str, request: Request) -> dict[str, Any]:
    platform, user = _ctx(request)
    _owned(platform, user, skill_id)
    platform.store.delete_shared_skill(skill_id)
    await _push(platform)
    return {"ok": True}
