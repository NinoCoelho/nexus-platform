"""/kb — Base de Conhecimento global (usuário) e /internal/kb (worker).

Leitura: por grant de grupo no espaço (ou ACL Entra no SharePoint); escrita:
master/kb-editor. Toda leitura passa por `Access` calculado AQUI, por
requisição, e é aplicada na consulta — 404 idêntico para inexistente e
proibido (não vaza existência). O worker nunca lê arquivos da KB: consulta o
gateway com o token de instância, que resolve o usuário dono do worker.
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


# --- usuário ---------------------------------------------------------------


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
    """Grants por espaço (subject = id do grupo ou "*") — só master."""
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


# --- worker (token efêmero de instância) -----------------------------------


def _worker_user(request: Request) -> tuple[Any, dict[str, Any]] | JSONResponse:
    from .llm_proxy import _instance_handle

    handle, error = _instance_handle(request)
    if error is not None:
        return error
    platform = _platform(request)
    user = platform.store.get_user(handle.user_id)
    if not user or user["status"] != "active" or not platform.enterprise.config.enterprise.kb.enabled:
        return JSONResponse({"ok": False, "error": "kb indisponível"}, status_code=403)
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
