# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Plan routes: user-driven plan approval (no LLM turn involved).

``POST /plans/approve-plan`` is what the web card's "Approve -> Execute" button
calls: it moves a ``draft`` plan to ``approved`` and logs it. The agent's own
``plan`` tool can still ``set_status`` in auto/execute mode; this route exists
so the approval needs no model round-trip (and works while a turn is idle).
``POST /plans/cancel-plan`` abandons a draft/approved plan (card "Cancel").
``GET /plans/plan?path=`` returns the current plan dict (same shape as the agent
``plan`` tool result) so the web card can refresh stale state.
"""

from __future__ import annotations

import asyncio
import posixpath
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import vault_plans as vp

router = APIRouter(prefix="/plans", tags=["plans"])


class ApprovePlanRequest(BaseModel):
    path: str


def _plan_ref(path: str) -> str:
    try:
        ref = vp.resolve_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if posixpath.normpath(ref) != ref or ref.count("/") != 1:
        raise HTTPException(status_code=400, detail="path must be plans/<name>.md")
    return ref


def _read(ref: str) -> vp.Plan:
    try:
        return vp.read_plan(ref)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"plan not found: {ref}") from None
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _approve(path: str) -> dict[str, Any]:
    ref = _plan_ref(path)
    plan = _read(ref)
    if plan.status == "draft":
        vp.set_status(plan, "approved", "approved by user (UI)")
        vp.write_plan(ref, plan)
    elif plan.status not in ("approved", "executing"):
        raise HTTPException(
            status_code=409, detail=f"plan is {plan.status!r}; only a draft can be approved"
        )
    return {"ok": True, "path": ref, "status": plan.status}


class CancelPlanRequest(BaseModel):
    path: str


def _cancel(path: str) -> dict[str, Any]:
    ref = _plan_ref(path)
    plan = _read(ref)
    if plan.status not in ("draft", "approved"):
        raise HTTPException(
            status_code=409,
            detail=f"plan is {plan.status!r}; only a draft or approved plan can be cancelled",
        )
    vp.set_status(plan, "abandoned", "cancelled by user (UI)")
    vp.write_plan(ref, plan)
    return {"ok": True, "path": ref, "status": plan.status}


def _get(path: str) -> dict[str, Any]:
    ref = _plan_ref(path)
    plan = _read(ref)
    return {"ok": True, "path": ref, "plan": plan.to_dict()}


@router.post("/approve-plan")
async def approve_plan(body: ApprovePlanRequest) -> dict[str, Any]:
    return await asyncio.to_thread(_approve, body.path)


@router.get("/plan")
async def get_plan(path: str) -> dict[str, Any]:
    return await asyncio.to_thread(_get, path)


@router.post("/cancel-plan")
async def cancel_plan(body: CancelPlanRequest) -> dict[str, Any]:
    return await asyncio.to_thread(_cancel, body.path)
