# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Notices raised by the user's own worker: bot messages, failures, questions, alarms.

``/internal/notices`` authenticates with the ephemeral instance token, so a worker can only
ever write to its owner's inbox. Everything it sends is untrusted text: capped, and the
``ref`` keeps only the keys listed here (never form fields).
"""

from __future__ import annotations

import collections
import time
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .notices import announce, announce_gone
from .routes_shared_requests import _worker_ctx

internal_router = APIRouter(prefix="/internal/notices")

RATE_MAX, RATE_WINDOW_S = 60, 600.0
_hits: dict[str, collections.deque[float]] = {}

_REF_TEXT = ("session_id", "run_session", "request_id", "run_id", "workflow_id", "stage_id",
             "form", "item_kind", "path", "item_id")


class NoticePayload(BaseModel):
    kind: Literal["bot_message", "bot_failure", "hitl", "alarm"]
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=2000)
    ref: dict[str, Any] = Field(default_factory=dict)
    dedupe_key: str = Field(min_length=1, max_length=200)


class ResolvePayload(BaseModel):
    dedupe_key: str = Field(default="", max_length=200)
    prefix: str = Field(default="", max_length=32)
    keep: list[str] = Field(default_factory=list, max_length=500)


def _clean_ref(ref: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {k: str(ref[k])[:512] for k in _REF_TEXT if ref.get(k)}
    if isinstance(ref.get("choices"), list):
        out["choices"] = [str(c)[:80] for c in ref["choices"][:6]]
    if isinstance(ref.get("bot"), dict):
        out["bot"] = {k: str(ref["bot"].get(k) or "")[:80] for k in ("id", "name", "handle")}
    if isinstance(ref.get("expires_at"), (int, float)):
        out["expires_at"] = float(ref["expires_at"])
    return out


def _over_limit(user_id: str) -> bool:
    now = time.monotonic()
    hits = _hits.setdefault(user_id, collections.deque())
    while hits and now - hits[0] > RATE_WINDOW_S:
        hits.popleft()
    if len(hits) >= RATE_MAX:
        return True
    hits.append(now)
    return False


@internal_router.post("")
async def add_notice(payload: NoticePayload, request: Request) -> Any:
    got = _worker_ctx(request)
    if isinstance(got, JSONResponse):
        return got
    platform, user = got
    uid = str(user["id"])
    known = platform.store.inbox_find_dedupe(uid, payload.dedupe_key)
    if known is not None:
        return {"ok": True, "id": known, "duplicate": True}
    if _over_limit(uid):
        return JSONResponse({"ok": False, "error": "rate_limited"}, status_code=429)
    ref = {**_clean_ref(payload.ref), "dedupe_key": payload.dedupe_key}
    nid = platform.store.inbox_add(uid, payload.kind, payload.title, payload.body, ref)
    await announce(platform, uid, nid)
    return {"ok": True, "id": nid}


@internal_router.post("/resolve")
async def resolve_notices(payload: ResolvePayload, request: Request) -> Any:
    got = _worker_ctx(request)
    if isinstance(got, JSONResponse):
        return got
    platform, user = got
    uid = str(user["id"])
    if not (payload.dedupe_key or payload.prefix):
        return JSONResponse({"ok": False, "error": "dedupe_key or prefix required"}, status_code=422)
    ids = platform.store.inbox_unread_ids(
        uid, dedupe_key=payload.dedupe_key, prefix=payload.prefix, keep=payload.keep)
    if ids:
        platform.store.inbox_mark_read(uid, ids)
        await announce_gone(platform, uid, ids, "notice_resolved")
    return {"ok": True, "resolved": len(ids)}
