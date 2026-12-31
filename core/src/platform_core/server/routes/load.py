# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``GET /internal/load``: the background work queued in this worker, for the Admin screen."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from ...agent.graphrag_manager import index_backlog

router = APIRouter(prefix="/internal", tags=["internal"])


@router.get("/load", include_in_schema=False)
async def load(request: Request) -> dict[str, Any]:
    svc = getattr(request.app.state, "workflow_service", None)
    runs = svc.load_stats() if svc is not None else {"active": 0, "queued": 0}
    return {"runs": runs, "index": index_backlog()}
