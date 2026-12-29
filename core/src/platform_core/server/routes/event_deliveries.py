# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The gateway's event queue talking to this worker. ``/internal/*`` is the gateway's own
control plane: its proxy never forwards it, so a user cannot reach these routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...workflows.model import GOOGLE_EVENTS, M365_EVENTS
from ...workflows.service import WorkflowService
from ...workflows.triggers import GOOGLE_EVENT, M365_EVENT
from .workflows import _svc

router = APIRouter(prefix="/internal/events", tags=["events"])
_SOURCES = {"m365": (M365_EVENT, M365_EVENTS), "google": (GOOGLE_EVENT, GOOGLE_EVENTS)}


class EventBody(BaseModel):
    source: str
    event: str
    payload: dict[str, Any] = {}


class DeliveryBody(EventBody):
    delivery_id: str = Field(min_length=1, max_length=64)
    workflow_id: str = Field(min_length=1, max_length=200)


def _event(body: EventBody) -> tuple[str, dict[str, Any]]:
    kind, events = _SOURCES.get(body.source, ("", set()))
    if body.event not in events:
        raise HTTPException(status_code=422, detail="unknown source or event")
    if len(json.dumps(body.payload)) > 16 * 1024:
        raise HTTPException(status_code=413, detail="payload too large")
    return kind, {**body.payload, "event": body.event}


@router.post("/match")
async def match(body: EventBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    return {"workflows": svc.match_event(*_event(body))}


@router.post("/deliveries")
async def deliver(body: DeliveryBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    return await svc.deliver(body.delivery_id, body.workflow_id, *_event(body))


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
