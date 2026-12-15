"""/admin/routing — observabilidade do roteamento NAIE (fase 4).

Somente master. Lê o audit trail `routing_decisions` (metadados de roteamento,
nunca conteúdo de mensagem): estado do gateway, decisões paginadas e resumo.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request

from .classifier import get_runtime
from .db import ROUTING_RETENTION_DAYS
from .routes_models import _master

admin_router = APIRouter(prefix="/admin/routing")


def _view(row: dict[str, Any]) -> dict[str, Any]:
    """Linha do DB → item da API: candidates parseado (None se ausente ou
    ilegível), sem o JSON cru."""
    out = dict(row)
    raw = out.pop("candidates_json", None)
    try:
        out["candidates"] = json.loads(raw) if raw else None
    except ValueError:
        out["candidates"] = None
    return out


@admin_router.get("/status")
def routing_status(request: Request) -> dict[str, Any]:
    _master(request)
    config = request.app.state.platform.config
    return {
        "shadow": bool(getattr(config, "shadow", False)),
        "max_total_attempts": int(config.max_total_attempts),
        "retention_days": ROUTING_RETENTION_DAYS,
        # NAIE 5: classificador de complexidade servido (+ sombra, se houver)
        "classifier": get_runtime(getattr(config, "classifier", None)).status(),
    }


@admin_router.get("/decisions")
def routing_decisions(
    request: Request,
    limit: int = 50,
    before_id: int | None = None,
    session_id: str | None = None,
    user_id: str | None = None,
    model: str | None = None,
    source: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    _master(request)
    limit = max(1, min(int(limit), 200))
    rows = request.app.state.platform.store.list_routing_decisions(
        limit + 1, before_id, session_id, user_id, model, source, status
    )
    page = rows[:limit]
    return {
        "items": [_view(r) for r in page],
        "next_before_id": page[-1]["id"] if len(rows) > limit else None,
    }


@admin_router.get("/summary")
def routing_summary(request: Request, days: int = 7) -> dict[str, Any]:
    _master(request)
    days = max(1, min(int(days), ROUTING_RETENTION_DAYS))
    return request.app.state.platform.store.routing_summary(days)
