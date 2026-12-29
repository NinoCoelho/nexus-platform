# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The gateway's event queue talking to this worker. ``/internal/*`` is the gateway's own
control plane: its proxy never forwards it, so a user cannot reach these routes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...workflows.model import GOOGLE_EVENTS, M365_EVENTS
from ...workflows.service import WorkflowService
from ...workflows.triggers import GOOGLE_EVENT, HOOK_EVENT, M365_EVENT
from .workflows import _svc

router = APIRouter(prefix="/internal/events", tags=["events"])
_CONNECTORS = {"m365": (M365_EVENT, M365_EVENTS), "google": (GOOGLE_EVENT, GOOGLE_EVENTS)}
_LOCAL_EVENTS = ("vault.", "kanban.", "flow.", "hook.")  # hook.: queued before the upgrade
_MAX_BYTES = {"m365": 16 * 1024, "google": 16 * 1024}
_MAX_OTHER_BYTES = 2 * 1024 * 1024  # 256 KiB webhook/hook bodies, which JSON escaping can inflate


class EventBody(BaseModel):
    source: str
    event: str
    payload: dict[str, Any] = {}


class DeliveryBody(EventBody):
    delivery_id: str = Field(min_length=1, max_length=64)
    workflow_id: str = Field(min_length=1, max_length=200)


class AckBody(BaseModel):
    seqs: list[int] = Field(max_length=500)


@dataclass
class Event:
    """One queued event as the engine sees it: what to match and what the run receives."""

    kind: str
    data: dict[str, Any]
    trigger: dict[str, Any]
    target: tuple[str, str, str | None] | None = None  # (workflow, trigger type, schedule)
    skip: tuple[str, ...] = ()


def _event(body: EventBody) -> Event:
    p = body.payload
    if len(json.dumps(p, ensure_ascii=False)) > _MAX_BYTES.get(body.source, _MAX_OTHER_BYTES):
        raise HTTPException(status_code=413, detail="payload too large")
    if body.source in _CONNECTORS and body.event in _CONNECTORS[body.source][1]:
        kind, data = _CONNECTORS[body.source][0], {**p, "event": body.event}
        return Event(kind, data, {"type": kind, "event": data, "depth": 1})
    if body.source == "hook":
        return Event(HOOK_EVENT, p, {"type": HOOK_EVENT, "event": p, "depth": 1})
    if body.source == "cron":
        wid, schedule = str(p.get("workflow", "")), str(p.get("schedule", ""))
        trigger = {"type": "cron", "schedule": schedule, "scheduled_at": p.get("scheduled_at")}
        return Event("cron", p, trigger, (wid, "cron", schedule))
    if body.source == "webhook":
        return Event("webhook", p, {"type": "webhook", "body": p.get("body")},
                     (str(p.get("workflow", "")), "webhook", None))
    if body.source == "local" and body.event.startswith(_LOCAL_EVENTS):
        data, depth = p.get("data") or {}, int(p.get("depth") or 0)
        return Event(body.event, data, {"type": body.event, "event": data, "depth": depth + 1},
                     skip=tuple(p.get("skip") or ()))
    raise HTTPException(status_code=422, detail="unknown source or event")


@router.get("/outbox")
async def outbox(svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    return {"events": svc.collect_outbox(), **svc.declarations()}


@router.post("/outbox/ack", status_code=204)
async def ack(body: AckBody, svc: WorkflowService = Depends(_svc)) -> None:
    svc.ack_outbox(body.seqs)


@router.post("/match")
async def match(body: EventBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    ev = _event(body)
    if ev.target is not None:
        return {"workflows": svc.match_target(*ev.target)}
    return {"workflows": [w for w in svc.match_event(ev.kind, ev.data) if w not in ev.skip]}


@router.post("/deliveries")
async def deliver(body: DeliveryBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    ev = _event(body)
    return await svc.deliver(body.delivery_id, body.workflow_id, ev.kind, ev.data, ev.trigger)


@router.post("/deliveries/{delivery_id}/retry")
async def retry(delivery_id: str, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    found = await svc.retry_delivery(delivery_id)
    if found is None:
        raise HTTPException(status_code=404, detail="unknown delivery")
    return found


@router.delete("/deliveries/{delivery_id}", status_code=204)
async def forget(delivery_id: str, svc: WorkflowService = Depends(_svc)) -> None:
    svc.forget_delivery(delivery_id)


@router.get("/deliveries/{delivery_id}")
async def delivery(delivery_id: str, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    found = svc.delivery_status(delivery_id)
    if found is None:
        raise HTTPException(status_code=404, detail="unknown delivery")
    return found
