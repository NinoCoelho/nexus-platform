# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/admin/routing — observability of NAIE routing (phase 4).

Master only. Reads the `routing_decisions` audit trail (routing metadata,
never message content): gateway state, paginated decisions and summary.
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
    """DB row → API item: candidates parsed (None if absent or
    unreadable), without the raw JSON."""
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
        "ttft_timeout_s": float(getattr(config, "ttft_timeout_s", 0.0)),
        "retention_days": ROUTING_RETENTION_DAYS,
        # NAIE 5: served complexity classifier (+ shadow, if any)
        "classifier": {
            **get_runtime(effective_classifier_cfg(platform)).status(),
            "source": "panel" if override else "toml",
            "override": override,
        },
    }


@admin_router.put("/classifier")
def set_classifier(request: Request, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Chooses the classifier from the panel (heuristic | spawn_router | onnx).
    Takes effect in all processes within a few seconds, without a restart. The heuristic
    remains the deterministic fallback of any implementation."""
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
            get_runtime(cfg).prepare()  # background download
        except Exception:
            pass  # the heuristic serves meanwhile; the status shows the reason
    return _status(request)


@admin_router.delete("/classifier")
def reset_classifier(request: Request) -> dict[str, Any]:
    """Removes the panel override: goes back to the TOML's [routing.classifier]."""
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
