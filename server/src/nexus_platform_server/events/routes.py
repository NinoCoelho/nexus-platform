# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The event queue over HTTP. The owner sees and acts on their own deliveries; the admin
sees state, error code and block of everyone's, never the content of an event."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ..auth import require_master, require_principal
from ..errors import ApiProblem
from .store import STATES, EventStore

router = APIRouter()

_ADMIN_FIELDS = ("id", "user_id", "source", "event", "workflow_id", "state", "attempts", "next_at",
                 "block_key", "error_code", "created_at", "updated_at")
_OWNER_FIELDS = (*_ADMIN_FIELDS, "error", "run_id")
_MAX_DETAILS = 8 * 1024  # a webhook body can be large; the list shows the small ones
_SUMMARY = ("subject", "name", "title", "path", "hook", "schedule", "workflow")


class Selection(BaseModel):
    """Which deliveries: these ids, or everything matching the filters (empty = all)."""

    ids: list[str] | None = Field(default=None, max_length=500)
    state: str | None = None
    workflow_id: str | None = Field(default=None, max_length=200)
    block_key: str | None = Field(default=None, max_length=200)
    since: float | None = None
    until: float | None = None


class RetryBody(Selection):
    fresh: bool = False  # run from the first step again


def _store(request: Request) -> EventStore:
    return request.app.state.platform.events


def _uid(request: Request) -> str:
    return require_principal(request.app.state.platform.auth, request).user_id


def _filters(state: str | None, workflow_id: str | None, block_key: str | None,
             since: float | None, until: float | None) -> dict[str, Any]:
    if state and state not in STATES:
        raise ApiProblem(422, "unknown state", code="invalid_state")
    return {"state": state, "workflow_id": workflow_id, "block_key": block_key, "since": since, "until": until}


@router.get("/api/event-queue")
async def mine(request: Request, state: str | None = None, workflow_id: str | None = None,
               block_key: str | None = None, since: float | None = None, until: float | None = None,
               limit: int = 100, offset: int = 0) -> dict[str, Any]:
    uid, store = _uid(request), _store(request)
    rows = store.search(user_id=uid, limit=min(max(limit, 1), 500), offset=max(offset, 0),
                        **_filters(state, workflow_id, block_key, since, until))
    items = []
    for r in rows:
        payload = r["payload"]["data"] if r["source"] == "local" else r["payload"]
        title = next((str(payload[k]) for k in _SUMMARY if payload.get(k)), "")
        items.append({**{k: r[k] for k in _OWNER_FIELDS if k != "user_id"}, "title": title,
                      "details": payload if len(json.dumps(payload, ensure_ascii=False)) <= _MAX_DETAILS
                      else {"truncated": True}})
    return {"items": items, **store.counts(uid)}


@router.post("/api/event-queue/retry")
async def retry(request: Request, body: RetryBody) -> dict[str, int]:
    uid, sel = _uid(request), body.model_dump(exclude={"ids", "fresh"})
    return {"count": _store(request).retry(user_id=uid, ids=body.ids, fresh=body.fresh, **_filters(**sel))}


@router.post("/api/event-queue/discard")
async def discard(request: Request, body: Selection) -> dict[str, int]:
    uid, sel = _uid(request), body.model_dump(exclude={"ids"})
    return {"count": _store(request).discard(user_id=uid, ids=body.ids, **_filters(**sel))}


@router.get("/admin/event-queue")
async def overview(request: Request, state: str | None = None, block_key: str | None = None,
                   limit: int = 100, offset: int = 0) -> dict[str, Any]:
    platform = request.app.state.platform
    require_master(require_principal(platform.auth, request))
    store = _store(request)
    rows = store.search(limit=min(max(limit, 1), 500), offset=max(offset, 0),
                        **_filters(state, None, block_key, None, None))
    emails: dict[str, str] = {}
    for r in rows:
        if r["user_id"] not in emails:
            emails[r["user_id"]] = str((platform.store.get_user(r["user_id"]) or {}).get("email") or "")
    return {"items": [{**{k: r[k] for k in _ADMIN_FIELDS}, "email": emails[r["user_id"]]} for r in rows],
            **store.counts()}
