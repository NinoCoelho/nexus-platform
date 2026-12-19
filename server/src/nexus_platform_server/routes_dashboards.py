# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Published dashboards — snapshot on the gateway (readers do not depend on the owner's worker).

Ingestion (owner's worker): ``PUT/DELETE /dashboards-pub/{slug}`` authenticated with the
ephemeral instance token (``Authorization: Bearer $NEXUS_INSTANCE_TOKEN``, the same one
as the LLM proxy — ``supervisor.get_by_token``); requires ``can_dashboards`` on the owner's group.

Reading: ``GET /dashboards-pub/{slug}`` (+ light ``/version`` for TV polling) and
``GET /d/{slug}`` (SPA). ``public`` requires no auth; ``restricted`` requires a session and
membership (user, plan/group, owner or master); ``private``/unpublished = 404.
The slug is permanent: unpublishing does not release it to another owner.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from .auth import Principal, require_principal
from .capabilities import flag_allowed
from .errors import ApiProblem

router = APIRouter()

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,79}$")
_MODES = ("private", "public", "restricted")
_MAX_BODY = 2 * 1024 * 1024
_NO_STORE = {"Cache-Control": "no-store"}

# Simple rate limit for public access (per IP, in-memory sliding window).
_PUBLIC_MAX = 300
_PUBLIC_WINDOW = 60.0
_public_hits: dict[str, deque[float]] = {}


# Push (SSE): in-memory broadcaster per slug (single-process gateway).
_SSE_PER_SLUG = 200
_SSE_PER_IP = 20
_SSE_HEARTBEAT = 20.0
_subs: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
_sse_ip: dict[str, int] = {}


def _notify(slug: str, event: dict[str, Any]) -> None:
    for q in list(_subs.get(slug, ())):
        q.put_nowait(event)


def _rate_limit_public(request: Request) -> None:
    key = request.client.host if request.client else "?"
    now = time.monotonic()
    hits = _public_hits.setdefault(key, deque())
    while hits and now - hits[0] > _PUBLIC_WINDOW:
        hits.popleft()
    if len(hits) >= _PUBLIC_MAX:
        raise ApiProblem(429, "too many requests", code="rate_limited")
    hits.append(now)


def _platform(request: Request) -> Any:
    return request.app.state.platform


def _not_found() -> ApiProblem:
    return ApiProblem(404, "not found", code="not_found")


def _worker_owner(request: Request) -> tuple[Any, str]:
    """Authenticates the worker (instance token) and checks the owner's group flag."""
    platform = _platform(request)
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    handle = platform.supervisor.get_by_token(token) if token else None
    if handle is None:
        raise ApiProblem(401, "invalid or missing worker instance token", code="unauthorized")
    user = platform.store.get_user(handle.user_id)
    if not user or user["status"] != "active":
        raise ApiProblem(403, "user inactive", code="forbidden")
    plan = platform.store.get_plan(str(user.get("plan_id") or ""))
    if not flag_allowed(plan, "can_dashboards"):
        raise ApiProblem(
            403, "dashboards are not enabled for your group — ask your admin",
            code="feature_disabled", params={"feature": "can_dashboards"},
        )
    return platform, str(user["id"])


def _str_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw if isinstance(x, (str, int)) and str(x)]


def _check_slug(slug: str) -> None:
    if not _SLUG_RE.match(slug):
        raise ApiProblem(422, "invalid slug", code="invalid_slug")


@router.put("/dashboards-pub/{slug}")
async def publish(slug: str, request: Request) -> JSONResponse:
    platform, owner = _worker_owner(request)
    _check_slug(slug)
    raw = await request.body()
    if len(raw) > _MAX_BODY:
        raise ApiProblem(413, "snapshot too large", code="payload_too_large")
    try:
        snap = json.loads(raw)
    except json.JSONDecodeError:
        snap = None
    if not isinstance(snap, dict) or not isinstance(snap.get("widgets"), list):
        raise ApiProblem(422, "invalid snapshot", code="invalid_snapshot")
    access = snap.get("access") if isinstance(snap.get("access"), dict) else {}
    mode = str(access.get("mode") or "private")
    if mode not in _MODES:
        raise ApiProblem(422, "invalid access mode", code="invalid_access")
    groups = _str_list(access.get("groups"))
    users = _str_list(access.get("users"))
    # The admin's current branding is embedded at publish time (the reader does not query settings).
    branding = platform.store.get_global_setting("branding")
    now = datetime.now(timezone.utc).isoformat()
    updated_at = str(snap.get("updated_at") or now)
    snap["slug"] = slug
    snap["branding"] = branding
    version = platform.store.upsert_published_dashboard(
        slug, owner,
        title=str(snap.get("title") or ""), access=mode, group_ids=groups, user_ids=users,
        snapshot=snap, branding=branding, updated_at=updated_at,
    )
    if version is None:
        raise ApiProblem(409, "slug belongs to another owner", code="slug_taken")
    if mode == "private":  # leitores atuais perdem o acesso
        _notify(slug, {"type": "unpublished"})
    else:
        _notify(slug, {"type": "version", "version": version})
    return JSONResponse(
        {"slug": slug, "version": version, "updated_at": updated_at, "url": f"/d/{slug}"},
        headers=_NO_STORE,
    )


@router.delete("/dashboards-pub/{slug}")
def unpublish(slug: str, request: Request) -> JSONResponse:
    platform, owner = _worker_owner(request)
    _check_slug(slug)
    res = platform.store.unpublish_dashboard(slug, owner)
    if res is False:
        raise _not_found()
    if res is None:
        raise ApiProblem(403, "slug belongs to another owner", code="forbidden")
    _notify(slug, {"type": "unpublished"})
    return JSONResponse({"slug": slug, "published": False}, headers=_NO_STORE)


def _readable_row(request: Request, slug: str) -> dict[str, Any]:
    """Published row the requester may read; otherwise raises 404/401/403."""
    platform = _platform(request)
    row = platform.store.get_published_dashboard(slug) if _SLUG_RE.match(slug) else None
    if not row or not row["published"] or row["access"] not in ("public", "restricted"):
        raise _not_found()
    if row["access"] == "public":
        _rate_limit_public(request)
        return row
    principal: Principal = require_principal(platform.auth, request)
    if principal.role == "master" or principal.user_id == row["owner_user_id"]:
        return row
    if principal.user_id in json.loads(row["user_ids_json"] or "[]"):
        return row
    user = platform.store.get_user(principal.user_id)
    plan_id = str((user or {}).get("plan_id") or "")
    if plan_id and plan_id in json.loads(row["group_ids_json"] or "[]"):
        return row
    raise ApiProblem(403, "no access to this dashboard", code="forbidden")


@router.get("/dashboards-pub/{slug}/version")
def read_version(slug: str, request: Request) -> JSONResponse:
    row = _readable_row(request, slug)
    return JSONResponse(
        {"slug": slug, "version": row["version"], "updated_at": row["updated_at"]},
        headers=_NO_STORE,
    )


def _sse(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


@router.get("/dashboards-pub/{slug}/events")
async def events(slug: str, request: Request) -> StreamingResponse:
    """SSE: ``version`` on each new snapshot; ``unpublished`` (and closes) on unpublish.
    Same ACL as the snapshot GET (Bearer; the viewer uses fetch-stream, not EventSource)."""
    row = _readable_row(request, slug)
    ip = request.client.host if request.client else "?"
    if len(_subs.get(slug, ())) >= _SSE_PER_SLUG or _sse_ip.get(ip, 0) >= _SSE_PER_IP:
        raise ApiProblem(429, "too many live connections", code="rate_limited")
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    _subs.setdefault(slug, set()).add(q)
    _sse_ip[ip] = _sse_ip.get(ip, 0) + 1

    async def gen():
        try:
            yield _sse("hello", {"version": row["version"]})
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), _SSE_HEARTBEAT)
                except asyncio.TimeoutError:
                    yield b": ping\n\n"
                    continue
                if ev["type"] == "unpublished":
                    yield _sse("unpublished", {})
                    return
                yield _sse("version", {"version": ev["version"]})
        finally:
            subs = _subs.get(slug)
            if subs is not None:
                subs.discard(q)
                if not subs:
                    _subs.pop(slug, None)
            n = _sse_ip.get(ip, 1) - 1
            if n > 0:
                _sse_ip[ip] = n
            else:
                _sse_ip.pop(ip, None)

    return StreamingResponse(
        gen(), media_type="text/event-stream",
        headers={**_NO_STORE, "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/dashboards-pub/{slug}")
def read_dashboard(slug: str, request: Request) -> JSONResponse:
    row = _readable_row(request, slug)
    snap = json.loads(row["snapshot_json"] or "{}")
    # The list of allowed groups/users does not leak to the reader: only the mode.
    snap["access"] = {"mode": row["access"]}
    snap["slug"] = slug
    # Current branding: admin changes show up without republishing (falls back to the embedded one).
    snap["branding"] = _platform(request).store.get_global_setting("branding") or snap.get("branding")
    snap["version"] = row["version"]
    snap["updated_at"] = row["updated_at"]
    return JSONResponse(snap, headers=_NO_STORE)


@router.get("/d/{slug}", include_in_schema=False)
def dashboard_page(slug: str, request: Request) -> FileResponse:
    """SPA. Does not decide access (the browser sends no Bearer on navigation): the JSON
    decides, and the SPA redirects to login on 401 and returns to this same address."""
    web_dist = _platform(request).config.web_dist_dir
    if web_dist is None or not (web_dist / "index.html").is_file():
        raise _not_found()
    return FileResponse(web_dist / "index.html", headers={"Cache-Control": "no-cache"})
