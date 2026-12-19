# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dashboard HTTP API (per-user worker). Definitions live in the vault.

Gated by the group permission ``can_dashboards`` via ``host_policy``.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ...dashboards import widgets as widget_registry
from ...dashboards.model import DashboardError, dump_yaml
from ...dashboards.publisher import DashboardPublisher, NullSink, PublishFailed, RefreshRateLimited, SinkResult
from ...dashboards.service import DashboardService
from ...dashboards.snapshot import build_snapshot

router = APIRouter(prefix="/dashboards", tags=["dashboards"])


def _svc(request: Request) -> DashboardService:
    svc = getattr(request.app.state, "dashboard_service", None)
    if svc is None:
        raise HTTPException(status_code=503, detail="dashboard service not initialised")
    if not svc.allowed():
        raise HTTPException(status_code=403, detail="feature_disabled:can_dashboards")
    return svc


def _publisher(request: Request, svc: DashboardService = Depends(_svc)) -> DashboardPublisher:
    """The wired publisher, or a sink-less one (no-op) so the routes work before the gateway is connected."""
    pub = getattr(request.app.state, "dashboard_publisher", None)
    if pub is None:
        pub = DashboardPublisher(svc)
        request.app.state.dashboard_publisher = pub
    return pub


class YamlBody(BaseModel):
    yaml: str


class CreateBody(BaseModel):
    title: str
    id: str | None = None


class PatchBody(BaseModel):
    title: str | None = None
    refresh: Any = None  # validated by the service (PT-BR errors); None = not sent


class DataBody(BaseModel):
    data: Any = None


def _view(d: Any) -> dict[str, Any]:
    return {"ok": True, "dashboard": d.to_dict()}


_EXPLAIN = {
    "feature_disabled": "o recurso de dashboards não está liberado para este usuário/grupo no gateway",
    "slug_taken": "o slug já pertence a outro dono no gateway; gere um novo slug (regenerate-slug)",
    "unauthorized": "o gateway recusou o token desta instância",
    "forbidden": "o gateway negou acesso a este slug",
    "network_error": "não foi possível alcançar o gateway",
    "payload_too_large": "o snapshot excede o limite do gateway",
}


def _gateway_error(res: SinkResult) -> HTTPException:
    code = res.code or "gateway_error"
    why = _EXPLAIN.get(code) or res.message or "falha ao falar com o gateway"
    where = f" (HTTP {res.status})" if res.status else ""
    return HTTPException(status_code=502, detail={
        "code": code, "status": res.status, "retryable": res.retryable,
        "message": f"Gateway recusou a operação{where}: {why}",
    })


def _call(fn: Any, *args: Any) -> Any:
    try:
        return fn(*args)
    except DashboardError as e:
        raise HTTPException(status_code=422, detail={"errors": e.errors}) from e
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="dashboard not found") from None
    except KeyError as e:
        raise HTTPException(status_code=404, detail=f"widget not found: {e.args[0]}") from None


@router.get("")
async def list_dashboards(pub: DashboardPublisher = Depends(_publisher)) -> dict[str, Any]:
    """Each valid item carries ``pending_approval`` and ``publish_status`` (same shape as ``GET /{did}``)."""
    items = pub.service.list()
    for it in items:
        if it.get("valid"):
            it["publish_status"] = _publish_status(pub, it["id"])
    return {"dashboards": items}


@router.get("/widget-types")
async def widget_types(svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return {"accepted": sorted(widget_registry.ACCEPTED), "planned": sorted(widget_registry.PLANNED)}


@router.get("/md-outline")
async def md_outline(path: str, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    """Headings of a vault ``.md`` (read-only) for the section picker."""
    try:
        rel, sections = widget_registry.md_outline(path)
    except widget_registry.WidgetNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except widget_registry.WidgetError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return {"path": rel, "sections": sections}


@router.get("/app-widgets")
async def app_widgets(folder: str, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return {"folder": folder, "widgets": _call(svc.list_app_widgets, folder)}


@router.post("", status_code=201)
async def create_dashboard(body: CreateBody, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _view(_call(svc.create, body.title, body.id))


def _publish_status(pub: DashboardPublisher, did: str) -> dict[str, Any]:
    st = pub.publish_status(did)
    return {k: st[k] for k in ("status", "last_error", "last_error_code", "last_error_at", "retryable", "published_at", "pending_approval")}


@router.get("/{did}")
async def get_dashboard(did: str, pub: DashboardPublisher = Depends(_publisher)) -> dict[str, Any]:
    d = _call(pub.service.get, did)
    return {**_view(d), "yaml": dump_yaml(d), "publish_status": _publish_status(pub, did)}


@router.put("/{did}")
async def save_dashboard(did: str, body: YamlBody, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _view(_call(svc.save, did, body.yaml, "ui"))


@router.patch("/{did}")
async def patch_dashboard(did: str, body: PatchBody, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    """``{title?, refresh?}`` (at least one). Neither moves the slug (public address) or ``updated_at``."""
    if body.title is None and body.refresh is None:
        raise HTTPException(status_code=422, detail={"errors": ["informe title e/ou refresh"]})
    d = None
    if body.title is not None:
        d = _call(svc.rename, did, body.title)
    if body.refresh is not None:
        d = _call(svc.set_refresh, did, body.refresh)
    return _view(d)


@router.delete("/{did}")
async def delete_dashboard(did: str, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    _call(svc.delete, did)
    return {"ok": True}


@router.post("/{did}/regenerate-slug")
async def regenerate_slug(did: str, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _view(_call(svc.regenerate_slug, did))


@router.put("/{did}/access")
async def set_access(did: str, body: dict[str, Any], svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _view(_call(svc.set_access, did, body, "ui"))


@router.post("/{did}/widgets", status_code=201)
async def add_widget(did: str, body: dict[str, Any], svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _view(_call(svc.add_widget, did, body, "ui"))


class ImportWidgetBody(BaseModel):
    folder: str
    widget_id: str


@router.post("/{did}/import-widget", status_code=201)
async def import_widget(did: str, body: ImportWidgetBody, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _view(_call(svc.import_app_widget, did, body.folder, body.widget_id, None, "ui"))


@router.patch("/{did}/widgets/{wid}")
async def update_widget(did: str, wid: str, body: dict[str, Any], svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _view(_call(svc.update_widget, did, wid, body, "ui"))


@router.delete("/{did}/widgets/{wid}")
async def remove_widget(did: str, wid: str, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _view(_call(svc.remove_widget, did, wid, "ui"))


@router.put("/{did}/widgets/{wid}/data")
async def set_data(did: str, wid: str, body: DataBody, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _view(_call(svc.set_data, did, wid, body.data))


@router.get("/{did}/widgets/{wid}/data")
async def widget_data(did: str, wid: str, svc: DashboardService = Depends(_svc)) -> dict[str, Any]:
    return _call(svc.resolve_widget, did, wid)


@router.get("/{did}/snapshot")
async def snapshot_preview(did: str, pub: DashboardPublisher = Depends(_publisher)) -> dict[str, Any]:
    """What would be published right now (no side effects on the gateway)."""
    d, _ = _call(lambda: pub.service.effective(pub.service.get(did)))
    return {
        "ok": True,
        "snapshot": await asyncio.to_thread(build_snapshot, d),
        "publish_status": _publish_status(pub, did),
    }


@router.post("/{did}/approve")
async def approve_dashboard(did: str, pub: DashboardPublisher = Depends(_publisher)) -> dict[str, Any]:
    """Human approval (UI only) of the access mode + sources currently in the YAML; republishes."""
    d = _call(pub.service.approve, did, "ui")
    return {**_view(d), "publish_status": _publish_status(pub, did)}


@router.post("/{did}/publish")
async def publish_dashboard(did: str, pub: DashboardPublisher = Depends(_publisher)) -> dict[str, Any]:
    try:
        snap = await pub.publish(did)
    except DashboardError as e:
        raise HTTPException(status_code=409, detail={"errors": e.errors}) from e
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="dashboard not found") from None
    except PublishFailed as e:
        raise _gateway_error(e.result) from e
    st = pub.publish_status(did)
    return {
        "ok": True, "slug": snap["slug"], "url": st["url"],
        "version": st["version"] if st["version"] is not None else snap.get("version"),
        "updated_at": snap["updated_at"], "delivered": not isinstance(pub.sink, NullSink),
    }


@router.post("/{did}/refresh")
async def refresh_dashboard(did: str, pub: DashboardPublisher = Depends(_publisher)) -> dict[str, Any]:
    """"Update now": recompute and push (1 per 5 s per dashboard; 429 beyond that)."""
    try:
        res = await pub.refresh_now(did)
    except RefreshRateLimited as e:
        raise HTTPException(
            status_code=429, detail={"errors": [str(e)]}, headers={"Retry-After": str(e.retry_after)},
        ) from e
    except DashboardError as e:
        raise HTTPException(status_code=409, detail={"errors": e.errors}) from e
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="dashboard not found") from None
    except PublishFailed as e:
        raise _gateway_error(e.result) from e
    return {"ok": True, "pushed": res["pushed"], "updated_at": res["snapshot"]["updated_at"],
            "publish_status": _publish_status(pub, did)}


@router.post("/{did}/unpublish")
async def unpublish_dashboard(did: str, pub: DashboardPublisher = Depends(_publisher)) -> dict[str, Any]:
    try:
        d = await pub.unpublish(did)
    except DashboardError as e:
        raise HTTPException(status_code=422, detail={"errors": e.errors}) from e
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="dashboard not found") from None
    except PublishFailed as e:
        raise _gateway_error(e.result) from e
    return _view(d)
