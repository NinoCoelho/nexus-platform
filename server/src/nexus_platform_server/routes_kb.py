# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/kb — global Knowledge Base (user) and /internal/kb (worker).

Read: by group grant on the space (or Entra ACL on SharePoint); write:
master/kb-editor. Every read goes through an `Access` computed HERE, per
request, and is applied in the query — identical 404 for nonexistent and
forbidden (existence doesn't leak). The worker never reads KB files: it queries the
gateway with the instance token, which resolves the user who owns the worker.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .auth import Principal
from .errors import ApiProblem
from .knowledge import KbError

router = APIRouter()


class DocPayload(BaseModel):
    space: str
    path: str
    content: str = Field(max_length=2_000_000)


class SpacePayload(BaseModel):
    name: str


class GrantsPayload(BaseModel):
    subjects: list[str] = Field(default_factory=list, max_length=200)  # plan_id ou "*"


class SearchPayload(BaseModel):
    query: str = Field(max_length=500)
    limit: int = 8


class ProposePayload(BaseModel):
    space: str = Field(max_length=100)
    path: str = Field(max_length=300)
    content: str = Field(max_length=2_000_000)
    title: str = Field(default="", max_length=200)
    reason: str = Field(default="", max_length=1000)


class DecidePayload(BaseModel):
    space: str | None = Field(default=None, max_length=100)  # o revisor pode trocar o destino
    path: str | None = Field(default=None, max_length=300)
    overwrite: bool = False
    note: str = Field(default="", max_length=500)


MAX_PENDING_PER_USER = 20


class ReadPayload(BaseModel):
    uri: str = Field(max_length=500)


def _platform(request: Request):
    return request.app.state.platform


def _principal(request: Request) -> Principal:
    principal = _platform(request).auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def _writer(request: Request) -> Principal:
    principal = _principal(request)
    if principal.role not in ("master", "kb-editor"):
        raise ApiProblem(403, "kb-editor or master only", code="kb_editor_required")
    return principal


def _master(request: Request) -> Principal:
    principal = _principal(request)
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal


def _enabled(request: Request):
    ent = _platform(request).enterprise
    if not ent.config.enterprise.kb.enabled:
        raise ApiProblem(404, "knowledge base disabled", code="kb_disabled")
    return ent


def _access(request: Request, user_id: str):
    ent = _enabled(request)
    return ent, ent.access_for(_platform(request).store.get_user(user_id))


def _err(exc: KbError) -> ApiProblem:
    return ApiProblem(exc.status, str(exc), code=exc.code, params=exc.params)


# --- user ------------------------------------------------------------------


@router.get("/kb/tree")
def kb_tree(request: Request) -> dict[str, Any]:
    principal = _principal(request)
    ent, access = _access(request, principal.user_id)
    sp = ent.index.list_visible(access, "sp")
    return {
        "spaces": ent.kb.tree(access),
        "can_write": principal.role in ("master", "kb-editor"),
        "is_master": principal.role == "master",
        "sharepoint_docs": len(sp),
        "sharepoint": [{"uri": d["uri"], "title": d["title"], "url": d["url"]} for d in sp[:300]],
    }


@router.get("/kb/search")
def kb_search(request: Request, q: str = "", limit: int = 8) -> dict[str, Any]:
    principal = _principal(request)
    ent, access = _access(request, principal.user_id)
    return {"results": ent.kb.search(q, access, limit)}


@router.get("/kb/doc")
def kb_read(request: Request, uri: str) -> dict[str, Any]:
    principal = _principal(request)
    ent, access = _access(request, principal.user_id)
    try:
        return ent.kb.read(uri, access)
    except KbError as exc:
        raise _err(exc) from exc


@router.put("/kb/doc")
def kb_put(payload: DocPayload, request: Request) -> dict[str, Any]:
    _writer(request)
    ent = _enabled(request)
    try:
        return ent.kb.put_doc(payload.space, payload.path, payload.content)
    except KbError as exc:
        raise _err(exc) from exc


@router.delete("/kb/doc")
def kb_delete(request: Request, uri: str) -> dict[str, Any]:
    from .knowledge import parse_uri

    _writer(request)
    ent = _enabled(request)
    try:
        source, ns, path = parse_uri(uri)
        if source != "kb":
            raise KbError("only KB documents are editable", 400, code="kb_only_kb_docs")
        return {"deleted": ent.kb.delete_doc(ns, path)}
    except KbError as exc:
        raise _err(exc) from exc


@router.post("/kb/spaces")
def kb_create_space(payload: SpacePayload, request: Request) -> dict[str, Any]:
    _writer(request)
    ent = _enabled(request)
    try:
        return {"space": ent.kb.create_space(payload.name)}
    except KbError as exc:
        raise _err(exc) from exc


@router.delete("/kb/spaces/{space}")
def kb_delete_space(space: str, request: Request) -> dict[str, Any]:
    _master(request)
    ent = _enabled(request)
    try:
        ent.kb.delete_space(space)
    except KbError as exc:
        raise _err(exc) from exc
    return {"deleted": space}


@router.get("/kb/grants")
def kb_grants(request: Request) -> dict[str, Any]:
    """Grants per space (subject = group id or "*") — master only."""
    _master(request)
    ent = _enabled(request)
    grants = ent.estore.kb_grants()
    return {"grants": {s: grants.get(s, []) for s in ent.kb.spaces()}}


@router.put("/kb/spaces/{space}/grants")
def kb_set_grants(space: str, payload: GrantsPayload, request: Request) -> dict[str, Any]:
    _master(request)
    ent = _enabled(request)
    from .knowledge import clean_space

    try:
        name = clean_space(space)
    except KbError as exc:
        raise _err(exc) from exc
    if name not in ent.kb.spaces():
        raise ApiProblem(404, "knowledge space not found", code="kb_space_not_found")
    store = _platform(request).store
    for subj in payload.subjects:
        if subj != "*" and store.get_plan(subj) is None:
            raise ApiProblem(404, f"no such group: {subj}", code="group_not_found", params={"id": subj})
    ent.estore.kb_set_grants(name, payload.subjects)
    return {"space": name, "subjects": sorted(set(payload.subjects))}


# --- agent proposals: human review (master / kb-editor) -----------------------


@router.get("/kb/proposals")
def kb_proposals(request: Request, status: str = "pending") -> dict[str, Any]:
    _writer(request)
    ent = _enabled(request)
    if status not in ("pending", "approved", "rejected"):
        raise ApiProblem(400, "invalid status", code="kb_proposal_status_invalid")
    items = ent.estore.kb_proposals(status)
    for it in items:
        it["exists"] = ent.kb.doc_exists(it["space"], it["path"])
        it["space_exists"] = it["space"] in ent.kb.spaces()
    return {"proposals": items}


@router.get("/kb/proposals/count")
def kb_proposals_count(request: Request) -> dict[str, Any]:
    _writer(request)
    return {"pending": _enabled(request).estore.kb_proposals_pending_count()}


@router.post("/kb/proposals/{pid}/approve")
def kb_proposal_approve(pid: str, payload: DecidePayload, request: Request) -> dict[str, Any]:
    principal = _writer(request)
    ent = _enabled(request)
    prop = ent.estore.kb_proposal_get(pid)
    if prop is None or prop["status"] != "pending":
        raise ApiProblem(404, "proposal not found or already decided", code="kb_proposal_not_found")
    space = payload.space or prop["space"]
    path = payload.path or prop["path"]
    try:
        if ent.kb.doc_exists(space, path) and not payload.overwrite:
            raise KbError("document already exists", 409, code="kb_doc_exists")
        # reserve the decision BEFORE writing: a double click does not publish twice
        if not ent.estore.kb_proposal_decide(pid, "approved", principal.user_id, payload.note):
            raise ApiProblem(404, "proposal not found or already decided", code="kb_proposal_not_found")
        try:
            doc = ent.kb.put_doc(space, path, prop["content"])
        except KbError:
            ent.estore.kb_proposal_revert(pid)
            raise
    except KbError as exc:
        raise _err(exc) from exc
    return {"approved": pid, **doc}


@router.post("/kb/proposals/{pid}/reject")
def kb_proposal_reject(pid: str, payload: DecidePayload, request: Request) -> dict[str, Any]:
    principal = _writer(request)
    ent = _enabled(request)
    if not ent.estore.kb_proposal_decide(pid, "rejected", principal.user_id, payload.note):
        raise ApiProblem(404, "proposal not found or already decided", code="kb_proposal_not_found")
    return {"rejected": pid}


# --- worker (ephemeral instance token) -----------------------------------


def _worker_user(request: Request) -> tuple[Any, dict[str, Any]] | JSONResponse:
    from .llm_proxy import _instance_handle

    handle, error = _instance_handle(request)
    if error is not None:
        return error
    platform = _platform(request)
    user = platform.store.get_user(handle.user_id)
    if not user or user["status"] != "active" or not platform.enterprise.config.enterprise.kb.enabled:
        return JSONResponse({"ok": False, "error": "kb unavailable"}, status_code=403)
    return platform.enterprise, user


@router.post("/internal/kb/search")
def internal_search(payload: SearchPayload, request: Request) -> JSONResponse:
    got = _worker_user(request)
    if isinstance(got, JSONResponse):
        return got
    ent, user = got
    results = ent.kb.search(payload.query, ent.access_for(user), payload.limit)
    return JSONResponse({"ok": True, "results": results})


@router.post("/internal/kb/read")
def internal_read(payload: ReadPayload, request: Request) -> JSONResponse:
    got = _worker_user(request)
    if isinstance(got, JSONResponse):
        return got
    ent, user = got
    try:
        doc = ent.kb.read(payload.uri, ent.access_for(user))
    except KbError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=exc.status)
    return JSONResponse({"ok": True, **doc})


@router.post("/internal/kb/propose")
def internal_propose(payload: ProposePayload, request: Request) -> JSONResponse:
    """The agent does NOT publish: it creates a pending proposal that master/kb-editor reviews.

    The destination is only a suggestion (the reviewer may change it); the content is untrusted
    data and only enters the KB after being approved by a human.
    """
    from .knowledge import clean_doc_path, clean_space

    got = _worker_user(request)
    if isinstance(got, JSONResponse):
        return got
    ent, user = got
    try:
        space = clean_space(payload.space)
        path = clean_doc_path(payload.path)
        if len(payload.content.encode("utf-8")) > ent.kb.max_doc_bytes:
            raise KbError("document too large", 413, code="kb_doc_too_large")
        if not payload.content.strip():
            raise KbError("empty document", 400, code="kb_invalid")
    except KbError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=exc.status)
    if ent.estore.kb_proposals_pending_count(user["id"]) >= MAX_PENDING_PER_USER:
        return JSONResponse(
            {"ok": False, "error": f"limit of {MAX_PENDING_PER_USER} pending proposals; wait for the review"},
            status_code=429,
        )
    prop = ent.estore.kb_proposal_add(
        user["id"], space, path, payload.title.strip(), payload.content, payload.reason.strip()
    )
    return JSONResponse({"ok": True, "proposal_id": prop["id"], "status": "pending", "space": space, "path": path})
