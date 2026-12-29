# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The event queue over HTTP. The owner sees and acts on their own deliveries; the admin
sees state, error code and block of everyone's, never the content of an event."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..auth import require_master, require_principal
from ..capabilities import flag_allowed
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
    error_code: str | None = Field(default=None, max_length=100)
    since: float | None = None
    until: float | None = None


class RetryBody(Selection):
    fresh: bool = False  # run from the first step again


class AgentAction(RetryBody):
    """``retry``/``discard`` asked by the user's own agent."""

    dry_run: bool = False  # say what would change, for the approval card
    unattended: bool = False  # no human in the turn: the retry limits apply
    caller_workflow: str | None = Field(default=None, max_length=200)


def _store(request: Request) -> EventStore:
    return request.app.state.platform.events


def _uid(request: Request) -> str:
    return require_principal(request.app.state.platform.auth, request).user_id


def _filters(state: str | None, workflow_id: str | None, block_key: str | None,
             since: float | None, until: float | None, error_code: str | None = None) -> dict[str, Any]:
    if state and state not in STATES:
        raise ApiProblem(422, "unknown state", code="invalid_state")
    return {"state": state, "workflow_id": workflow_id, "block_key": block_key, "since": since, "until": until,
            "error_code": error_code}


def _items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = []
    for r in rows:
        payload = r["payload"]["data"] if r["source"] == "local" else r["payload"]
        title = next((str(payload[k]) for k in _SUMMARY if payload.get(k)), "")
        items.append({**{k: r[k] for k in _OWNER_FIELDS if k != "user_id"}, "title": title,
                      "details": payload if len(json.dumps(payload, ensure_ascii=False)) <= _MAX_DETAILS
                      else {"truncated": True}})
    return items


@router.get("/api/event-queue")
async def mine(request: Request, state: str | None = None, workflow_id: str | None = None,
               block_key: str | None = None, since: float | None = None, until: float | None = None,
               limit: int = 100, offset: int = 0) -> dict[str, Any]:
    uid, store = _uid(request), _store(request)
    rows = store.search(user_id=uid, limit=min(max(limit, 1), 500), offset=max(offset, 0),
                        **_filters(state, workflow_id, block_key, since, until))
    return {"items": _items(rows), **store.counts(uid)}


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


# -- the user's own agent (worker instance token) -----------------------------------


def _agent_user(request: Request) -> tuple[str, JSONResponse | None]:
    """The user comes from the token, never from the request."""
    from ..llm_proxy import _instance_handle

    handle, error = _instance_handle(request)
    if error is not None:
        return "", error
    platform = request.app.state.platform
    user = platform.store.get_user(handle.user_id) or {}
    if user.get("role") != "master" and not flag_allowed(
            platform.store.get_plan(str(user.get("plan_id") or "")), "can_workflows"):
        return "", JSONResponse({"ok": False, "error": "feature_disabled"}, status_code=403)
    return handle.user_id, None


@router.get("/internal/event-queue")
async def agent_list(request: Request, state: str | None = None, workflow_id: str | None = None,
                     error_code: str | None = None, limit: int = 50, offset: int = 0) -> Any:
    uid, error = _agent_user(request)
    if error is not None:
        return error
    store = _store(request)
    rows = store.search(user_id=uid, limit=min(max(limit, 1), 200), offset=max(offset, 0),
                        **_filters(state, workflow_id, None, None, None, error_code))
    return {"items": [{k: v for k, v in i.items() if k != "details"} for i in _items(rows)], **store.counts(uid)}


@router.post("/internal/event-queue/{action}")
async def agent_act(action: str, request: Request, body: AgentAction) -> Any:
    uid, error = _agent_user(request)
    if error is not None:
        return error
    if action not in ("retry", "discard"):
        raise ApiProblem(404, "unknown action", code="not_found")
    store = _store(request)
    sel = body.model_dump(exclude={"ids", "fresh", "dry_run", "unattended", "caller_workflow"})
    filters = {"user_id": uid, "ids": body.ids, **_filters(**sel)}
    limits = ({"fresh": body.fresh, "auto": body.unattended, "caller_workflow": body.caller_workflow}
              if action == "retry" else {})
    if body.dry_run:
        rows = store.affected(action, **limits, **filters)
        breakdown = Counter((r["workflow_id"], r["error_code"] or r["state"]) for r in rows)
        return {"count": len(rows), "ids": [r["id"] for r in rows[:500]],
                "breakdown": [{"workflow_id": w, "reason": why, "count": n} for (w, why), n in breakdown.items()]}
    return {"count": (store.retry if action == "retry" else store.discard)(**limits, **filters)}
