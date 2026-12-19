# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/routing — observabilidade do roteamento NAIE (fase 4).

Somente master. Lê o audit trail `routing_decisions` (metadados de roteamento,
nunca conteúdo de mensagem): estado do gateway, decisões paginadas e resumo.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Body, Request

from .classifier import (
    OVERRIDE_KEY,
    ClassifierRuntime,
    apply_override,
    effective_classifier_cfg,
    get_runtime,
    invalidate_override_cache,
    read_override,
    sanitize_override,
)
from .db import ROUTING_RETENTION_DAYS
from .errors import ApiProblem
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
    return _status(request)


def _status(request: Request) -> dict[str, Any]:
    platform = request.app.state.platform
    config = platform.config
    override = read_override(platform, fresh=True)
    return {
        "shadow": bool(getattr(config, "shadow", False)),
        "max_total_attempts": int(config.max_total_attempts),
        "retention_days": ROUTING_RETENTION_DAYS,
        # NAIE 5: classificador de complexidade servido (+ sombra, se houver)
        "classifier": {
            **get_runtime(effective_classifier_cfg(platform)).status(),
            "source": "panel" if override else "toml",
            "override": override,
        },
    }


@admin_router.put("/classifier")
def set_classifier(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Escolhe o classificador pelo painel (heuristic | spawn_router | onnx).
    Vale em todos os processos em poucos segundos, sem restart. O heurístico
    continua sendo o fallback determinístico de qualquer implementação."""
    _master(request)
    platform = request.app.state.platform
    try:
        override = sanitize_override(body)
    except ValueError as e:
        raise ApiProblem(422, str(e), code="invalid_classifier") from e
    cfg = apply_override(platform.config.classifier, override)
    if cfg.implementation != "heuristic" and ClassifierRuntime(cfg).served.name.startswith(
        "heuristic"
    ):
        raise ApiProblem(422, "classifier config is not usable", code="invalid_classifier")
    platform.store.set_global_setting(OVERRIDE_KEY, override)
    invalidate_override_cache(platform)
    if cfg.implementation == "spawn_router":
        try:
            get_runtime(cfg).prepare()  # download em segundo plano
        except Exception:
            pass  # o heurístico serve enquanto isso; o status mostra o motivo
    return _status(request)


@admin_router.delete("/classifier")
def reset_classifier(request: Request) -> dict[str, Any]:
    """Remove o override do painel: volta ao [routing.classifier] do TOML."""
    _master(request)
    platform = request.app.state.platform
    platform.store.delete_global_setting(OVERRIDE_KEY)
    invalidate_override_cache(platform)
    return _status(request)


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
