# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Offboarding (master) and handover (recipient) HTTP surface — see offboarding.py.

* ``/admin/offboarding/*``: master only (offboard, grant, revoke, delete, audit, list).
* ``/api/handover/*``: any ACTIVE user, but only for sources where an active, non-revoked
  grant names them (otherwise a uniform 404). Registered before the ``/api`` catch-all
  proxy (app.py) so the engine's proxy never shadows it.
"""

from __future__ import annotations

import posixpath
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import offboarding as ob
from .auth import Principal
from .errors import ApiProblem

admin_router = APIRouter(prefix="/admin/offboarding")
user_router = APIRouter(prefix="/api/handover")


def _platform(request: Request) -> Any:
    return request.app.state.platform


def _master(request: Request) -> Principal:
    principal = _platform(request).auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


def _principal(request: Request) -> Principal:
    principal = _platform(request).auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


class OffboardPayload(BaseModel):
    reason: str = ""


class GrantPayload(BaseModel):
    recipient_user_id: str = Field(default="", max_length=80)
    reason: str = ""
    include_history: bool = False


class DeletePayload(BaseModel):
    confirm_email: str = ""


class ImportPayload(BaseModel):
    files: list[str] = Field(default_factory=list, max_length=ob.MAX_IMPORT_FILES * 4)
    folders: list[str] = Field(default_factory=list, max_length=200)
    sessions: list[str] = Field(default_factory=list, max_length=ob.MAX_SESSIONS_PER_IMPORT)
    dry_run: bool = False


# --- admin -------------------------------------------------------------------------------
def _grant_view(store: Any, g: dict[str, Any]) -> dict[str, Any]:
    rec = store.get_user(g["recipient_user_id"])
    return {
        "id": g["id"], "source_user_id": g["source_user_id"],
        "recipient_user_id": g["recipient_user_id"],
        "recipient_email": rec["email"] if rec else "",
        "granted_by": g["granted_by"], "reason": g["reason"],
        "include_history": bool(g["include_history"]),
        "created_at": g["created_at"], "revoked_at": g["revoked_at"],
    }


@admin_router.get("")
def list_offboarded(request: Request) -> dict[str, Any]:
    """Offboarded accounts with their grants (active and revoked)."""
    _master(request)
    store = _platform(request).store
    accounts = []
    for u in store.list_users():
        if u["status"] != "offboarded":
            continue
        events = [a for a in store.list_offboard_audit(limit=50, user_id=u["id"], actions=["offboard"])
                  if a["target_user"] == u["id"]]
        accounts.append({
            "id": u["id"], "email": u["email"], "role": u["role"], "created_at": u["created_at"],
            "offboarded_at": events[0]["ts"] if events else None,
            "offboarded_by": events[0]["actor"] if events else None,
            "reason": events[0]["reason"] if events else "",
            "grants": [_grant_view(store, g) for g in store.list_handover_grants(source_user_id=u["id"])],
        })
    return {"accounts": accounts, "limits": {
        "max_import_files": ob.MAX_IMPORT_FILES, "max_import_bytes": ob.MAX_IMPORT_BYTES,
    }}


@admin_router.post("/users/{user_id}/offboard")
async def offboard(user_id: str, payload: OffboardPayload, request: Request) -> dict[str, Any]:
    principal = _master(request)
    return await ob.offboard_user(_platform(request), principal.user_id, user_id, payload.reason)


@admin_router.post("/users/{user_id}/grants")
def grant(user_id: str, payload: GrantPayload, request: Request) -> dict[str, Any]:
    principal = _master(request)
    platform = _platform(request)
    g = ob.grant_handover(
        platform, principal.user_id, user_id, payload.recipient_user_id,
        payload.reason, payload.include_history,
    )
    return _grant_view(platform.store, g)


@admin_router.delete("/grants/{grant_id}")
def revoke(grant_id: str, request: Request) -> dict[str, Any]:
    principal = _master(request)
    platform = _platform(request)
    return _grant_view(platform.store, ob.revoke_grant(platform, principal.user_id, grant_id))


@admin_router.post("/grants/{grant_id}/revoke")
def revoke_post(grant_id: str, request: Request) -> dict[str, Any]:
    return revoke(grant_id, request)


@admin_router.delete("/users/{user_id}")
async def delete_account(user_id: str, payload: DeletePayload, request: Request) -> dict[str, Any]:
    principal = _master(request)
    return await ob.delete_user(_platform(request), principal.user_id, user_id, payload.confirm_email)


@admin_router.post("/users/{user_id}/delete")
async def delete_account_post(user_id: str, payload: DeletePayload, request: Request) -> dict[str, Any]:
    return await delete_account(user_id, payload, request)


@admin_router.get("/audit")
def list_audit(
    request: Request, limit: int = 100, user_id: str | None = None,
    action: str | None = None, before_id: int | None = None, offset: int = 0,
) -> dict[str, Any]:
    """``action``: one or comma-separated actions. Page with ``before_id`` (id of the last row
    seen; stable while new rows arrive) or ``offset``."""
    _master(request)
    actions = [a.strip() for a in (action or "").split(",") if a.strip()]
    return {"items": _platform(request).store.list_offboard_audit(
        limit=limit, user_id=user_id, actions=actions or None, before_id=before_id, offset=offset)}


# --- recipient ---------------------------------------------------------------------------
def _ctx(request: Request, source_id: str) -> tuple[Any, Principal, dict[str, Any], dict[str, Any], ob.SourceWorker]:
    platform = _platform(request)
    principal = _principal(request)
    grant, source = ob.resolve_handover(platform, principal.user_id, source_id)
    return platform, principal, grant, source, ob.SourceWorker(platform.supervisor, source_id)


def _browse(platform: Any, principal: Principal, source_id: str, kind: str, **detail: Any) -> None:
    ob.audit(
        platform.store, actor=principal.user_id, target_user=source_id, recipient=principal.user_id,
        action="handover_browse", op_id=ob.new_op_id(), detail={"kind": kind, **detail},
    )


@user_router.get("/grants")
def my_grants(request: Request) -> dict[str, Any]:
    platform = _platform(request)
    principal = _principal(request)
    out = []
    for g in platform.store.list_handover_grants(recipient_user_id=principal.user_id, active_only=True):
        src = platform.store.get_user(g["source_user_id"])
        if not src or src["status"] != "offboarded":
            continue
        out.append({
            "id": g["id"], "source_user_id": src["id"], "source_email": src["email"],
            "source_name": ob.source_name(src["email"]), "include_history": bool(g["include_history"]),
            "created_at": g["created_at"],
        })
    return {"grants": out, "limits": {
        "max_import_files": ob.MAX_IMPORT_FILES, "max_import_bytes": ob.MAX_IMPORT_BYTES,
    }}


@user_router.get("/{source_id}/tree")
async def tree(source_id: str, request: Request, folder: str | None = None) -> dict[str, Any]:
    platform, principal, _g, source, sw = _ctx(request, source_id)
    entries = await sw.tree(source)
    if folder:
        rel = ob.assert_allowed_path(source, folder)
        entries = [e for e in entries if e["path"] == rel or e["path"].startswith(rel + "/")]
    _browse(platform, principal, source_id, "tree", folder=folder or "", entries=len(entries))
    return {"entries": entries}


@user_router.get("/{source_id}/file")
async def read_file(source_id: str, path: str, request: Request) -> dict[str, Any]:
    platform, principal, _g, source, sw = _ctx(request, source_id)
    rel = ob.assert_allowed_path(source, path)
    try:
        data, truncated = await sw.read_bytes("/vault/raw", {"path": rel}, ob.PREVIEW_BYTES)
    except FileNotFoundError:
        raise ApiProblem(404, "not found", code="not_found") from None
    binary = b"\x00" in data[:4096]
    _browse(platform, principal, source_id, "file", path=rel, bytes=len(data))
    return {
        "path": rel, "binary": binary, "truncated": truncated,
        "content": "" if binary else data.decode("utf-8", errors="replace"),
    }


@user_router.get("/{source_id}/search")
async def search(
    source_id: str, request: Request, q: str = "", type: str | None = None,
    folder: str | None = None, since: str | None = None, until: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    platform, principal, _g, source, sw = _ctx(request, source_id)
    limit = max(1, min(int(limit), 200))
    types = ob.parse_types(type)
    t_from, t_to = ob.parse_when(since, "since"), ob.parse_when(until, "until")
    prefix = ob.assert_allowed_path(source, folder) + "/" if folder else ""
    tree_entries = await sw.tree(source)  # visible files: path/size/mtime (credentials, symlinks out)
    meta = {e["path"]: e for e in tree_entries if e["type"] == "file"}
    q = q.strip()
    hits: list[dict[str, Any]]
    if q:
        resp = await sw.get("/vault/search", {"q": q, "limit": min(limit * 4, 400)})
        if resp.status_code != 200:
            raise ApiProblem(502, "source worker error", code="source_unavailable")
        hits = [h for h in (resp.json().get("results") or []) if isinstance(h, dict)]
    else:  # filter-only browsing
        hits = [{"path": p, "snippet": ""} for p in meta]
    out: list[dict[str, Any]] = []
    for h in hits:
        p = h.get("path")
        m = meta.get(p) if isinstance(p, str) else None
        if m is None:  # not visible (credential-like / symlink / unknown): drop
            continue
        if prefix and not p.startswith(prefix):
            continue
        if types and posixpath.splitext(p.lower())[1].lstrip(".") not in types:
            continue
        mtime = m.get("mtime")
        if (t_from is not None or t_to is not None) and not isinstance(mtime, (int, float)):
            continue
        if t_from is not None and mtime < t_from:
            continue
        if t_to is not None and mtime > t_to:
            continue
        out.append({"path": p, "snippet": str(h.get("snippet") or ""), "size": m.get("size"), "mtime": mtime})
        if len(out) >= limit:
            break
    _browse(platform, principal, source_id, "search", q=q[:200], type=type or "", folder=folder or "",
            since=since or "", until=until or "", results=len(out))
    return {"results": out, "count": len(out), "q": q}


def _need_history(grant: dict[str, Any]) -> None:
    if not grant["include_history"]:
        raise ApiProblem(403, "chat history was not included in this handover", code="history_not_granted")


@user_router.get("/{source_id}/sessions")
async def sessions(source_id: str, request: Request, limit: int = 100) -> dict[str, Any]:
    from .routes_sessions import _iso_ts, _worker_sessions

    platform, principal, grant, _source, sw = _ctx(request, source_id)
    _need_history(grant)
    handle = await sw.handle()
    try:
        rows = await _worker_sessions(handle, max(1, min(int(limit), 500)))
    except RuntimeError:
        raise ApiProblem(502, "source worker error", code="source_unavailable") from None
    _browse(platform, principal, source_id, "sessions", count=len(rows))
    return {"sessions": [{
        "id": str(r.get("id") or ""), "title": str(r.get("title") or ""),
        "created_at": _iso_ts(r.get("created_at")), "updated_at": _iso_ts(r.get("updated_at")),
        "archived": bool(r.get("archived")),
    } for r in rows]}


async def _session_body(platform: Any, sw: Any, source_id: str, sid: str) -> bytes:
    """Redacted, size-capped markdown for one session (FileNotFoundError if missing)."""
    data, _t = await sw.read_bytes(f"/sessions/{sid}/export", {}, ob.MAX_SESSION_MD_BYTES)
    text = ob.redact_session_markdown(platform, source_id, data.decode("utf-8", errors="replace"))
    return text.encode("utf-8")[: ob.MAX_TEXT_BYTES].decode("utf-8", errors="ignore").encode("utf-8")


@user_router.post("/{source_id}/import")
async def import_items(source_id: str, payload: ImportPayload, request: Request) -> dict[str, Any]:
    platform, principal, grant, source, sw = _ctx(request, source_id)
    if payload.sessions:
        _need_history(grant)
        for sid in payload.sessions:
            if not ob.SESSION_ID.match(sid):
                raise ApiProblem(400, "invalid session id", code="invalid_session_id")
    items, skipped = await ob.plan_import(source, sw, payload.files, payload.folders)
    # Session markdown sizes are only known after the export: cap files + sessions together
    # (same accounting for dry_run and the real import).
    bodies: dict[str, bytes] = {}
    for sid in dict.fromkeys(payload.sessions):
        try:
            bodies[sid] = await _session_body(platform, sw, source_id, sid)
        except FileNotFoundError:
            skipped.append({"path": f"session:{sid}", "reason": "not_found"})
    total = ob.enforce_caps(items, extra_files=len(bodies), extra_bytes=sum(map(len, bodies.values())))
    dest_dir = ob.import_dest_dir(str(source["email"]))
    if payload.dry_run:
        return {"dry_run": True, "dest_dir": dest_dir, "files": len(items), "sessions": len(bodies),
                "bytes": total, "skipped": skipped,
                "limits": {"max_files": ob.MAX_IMPORT_FILES, "max_bytes": ob.MAX_IMPORT_BYTES}}
    try:
        rhandle = await platform.supervisor.ensure(principal.user_id)
    except Exception as exc:
        raise ApiProblem(503, "your worker is unavailable", code="recipient_unavailable") from exc
    platform.supervisor.touch(rhandle)
    taken = await ob.recipient_taken(rhandle)
    imported: list[dict[str, Any]] = []
    done_bytes = 0
    for ent in items:
        rel = ent["path"]
        try:
            data, truncated = await sw.read_bytes("/vault/raw", {"path": rel}, ob.MAX_BINARY_BYTES)
        except FileNotFoundError:
            skipped.append({"path": rel, "reason": "not_found"})
            continue
        if truncated:
            skipped.append({"path": rel, "reason": "too_large"})
            continue
        dest = f"{dest_dir}/{rel}"
        if not ob.is_text(rel, data):
            dest = ob.binary_safe_leaf(dest)
        dest = ob.unique_path(dest, taken)
        err = await ob.write_to_recipient(rhandle, dest, data)
        if err:
            skipped.append({"path": rel, "reason": err})
            continue
        imported.append({"src": rel, "dest": dest, "bytes": len(data), "kind": "file"})
        done_bytes += len(data)
    for sid, body in bodies.items():
        dest = ob.unique_path(f"{dest_dir}/sessions/{sid}.md", taken)
        err = await ob.write_to_recipient(rhandle, dest, body)
        if err:
            skipped.append({"path": f"session:{sid}", "reason": err})
            continue
        imported.append({"src": f"session:{sid}", "dest": dest, "bytes": len(body), "kind": "session"})
        done_bytes += len(body)
    ob.audit(
        platform.store, actor=principal.user_id, target_user=source_id, recipient=principal.user_id,
        action="handover_import", op_id=ob.new_op_id(),
        detail={"grant_id": grant["id"], "dest_dir": dest_dir, "bytes": done_bytes,
                "imported": imported, "skipped": skipped},
    )
    return {"dest_dir": dest_dir, "imported": imported, "skipped": skipped,
            "count": len(imported), "bytes": done_bytes}
