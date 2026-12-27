# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Workflow HTTP API (per-user worker). Definitions live in the vault.

Gated by the group permission ``can_workflows`` via ``host_policy`` (the
gateway writes it into the live state file; no respawn needed to revoke).
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ...workflows.connectors import build_catalog
from ...workflows.model import ManifestError, load_yaml
from ...workflows.service import WorkflowService
from ...workflows.triggers_catalog import TRIGGERS

router = APIRouter(prefix="/workflows", tags=["workflows"])


def _svc(request: Request) -> WorkflowService:
    svc = getattr(request.app.state, "workflow_service", None)
    if svc is None:
        raise HTTPException(status_code=503, detail="workflow service not initialised")
    if not svc.allowed():
        raise HTTPException(status_code=403, detail="feature_disabled:can_workflows")
    return svc


class YamlBody(BaseModel):
    yaml: str


class RunBody(BaseModel):
    input: dict[str, Any] = {}
    event: dict[str, Any] | None = None  # sample event so steps reading ${trigger.event.x} can be tested
    body: dict[str, Any] | None = None  # sample webhook body for ${trigger.body.x}
    test: bool = False  # test run: stages with a `pin` mapping return it instead of executing


class StageTestBody(BaseModel):
    input: dict[str, Any] = {}
    event: dict[str, Any] | None = None
    body: dict[str, Any] | None = None
    from_run: str | None = None  # reuse that run's trigger data and finished-stage outputs


class HookBody(BaseModel):
    hook: str
    source: str
    idempotency_key: str
    payload_b64: str = ""


class ResumeBody(BaseModel):
    answer: dict[str, Any] | None = None


def _graph(text: str) -> dict[str, Any]:
    """Nodes/edges for the read-only graph view; tolerant of invalid YAML."""
    try:
        wf = load_yaml(text)
    except ManifestError as e:
        return {"valid": False, "errors": e.errors, "nodes": [], "edges": [], "triggers": []}
    return {
        "valid": True,
        "errors": [],
        "name": wf.name,
        "triggers": [{"type": t.type, **t.config} for t in wf.triggers],
        "nodes": [{"id": s.id, "type": s.type, "run_if": s.run_if} for s in wf.stages],
        "edges": [[d, s.id] for s in wf.stages for d in s.run_after],
    }


_MAX_HOOK_BYTES = 256 * 1024
_HOOK_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_SOURCE_RE = re.compile(r"^satellite:[A-Za-z0-9_-]{1,64}$")
_KEY_RE = re.compile(r"^[a-f0-9]{32}$")


@router.post("/events/hook", status_code=202)
async def receive_hook(body: HookBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    """Hook pushed by a satellite, relayed by the gateway (which sets ``source`` from the
    authenticated device). 202 means the event is in the durable outbox; a duplicate
    idempotency key is also 202 (``duplicate: true``) so retries are safe."""
    if not (_HOOK_RE.match(body.hook) and _SOURCE_RE.match(body.source) and _KEY_RE.match(body.idempotency_key)):
        raise HTTPException(status_code=422, detail="invalid hook, source or idempotency_key")
    try:
        raw = base64.b64decode(body.payload_b64, validate=True) if body.payload_b64 else b""
    except ValueError:
        raise HTTPException(status_code=422, detail="payload_b64 is not valid base64") from None
    if len(raw) > _MAX_HOOK_BYTES:
        raise HTTPException(status_code=413, detail="payload too large")
    try:
        payload: Any = json.loads(raw) if raw else {}
    except ValueError:
        payload = {"raw": raw.decode("utf-8", errors="replace")}
    new = svc.emit_hook(body.hook, body.source, payload, body.idempotency_key)
    return {"ok": True, "duplicate": not new}


class M365EventBody(BaseModel):
    event: str
    idempotency_key: str
    payload: dict[str, Any] = {}


_M365_KEY_RE = re.compile(r"^[A-Za-z0-9_.:=-]{1,200}$")


def _receive_event(body: M365EventBody, events: set[str], emit: Any) -> dict[str, Any]:
    if body.event not in events or not _M365_KEY_RE.match(body.idempotency_key):
        raise HTTPException(status_code=422, detail="invalid event or idempotency_key")
    if len(json.dumps(body.payload)) > 16 * 1024:
        raise HTTPException(status_code=413, detail="payload too large")
    return {"ok": True, "duplicate": not emit(body.event, body.payload, body.idempotency_key)}


@router.post("/events/m365", status_code=202)
async def receive_m365(body: M365EventBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    """Microsoft 365 event polled by the gateway (trusted channel, like ``/events/hook``).
    202 = in the durable outbox; a duplicate key is also 202 (``duplicate: true``)."""
    from ...workflows.model import M365_EVENTS

    return _receive_event(body, M365_EVENTS, svc.emit_m365)


@router.post("/events/google", status_code=202)
async def receive_google(body: M365EventBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    """Google event polled by the gateway; same contract as ``/events/m365``."""
    from ...workflows.model import GOOGLE_EVENTS

    return _receive_event(body, GOOGLE_EVENTS, svc.emit_google)


@router.get("")
async def list_workflows(svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    return {"workflows": svc.list()}


class DocBody(BaseModel):
    doc: dict[str, Any]


_MAX_DOC_BYTES = 256 * 1024


@router.post("/parse")
async def parse_yaml(body: YamlBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    """YAML → plain JSON for the visual editor. Semantic problems do not block it: the canvas
    can open (and fix) a workflow that the validator rejects. Only YAML that is not a mapping fails."""
    if len(body.yaml.encode("utf-8")) > _MAX_DOC_BYTES:
        raise HTTPException(status_code=413, detail="workflow too large")
    try:
        doc = yaml.safe_load(body.yaml)
    except yaml.YAMLError as e:
        return {"ok": False, "doc": None, "errors": [f"invalid YAML: {e}"]}
    if not isinstance(doc, dict):
        return {"ok": False, "doc": None, "errors": ["manifest must be a mapping"]}
    # safe_load can yield dates/sets; round-trip through JSON so the client gets plain data.
    return {"ok": True, "doc": json.loads(json.dumps(doc, default=str)), "errors": svc.validate(body.yaml)}


@router.post("/render")
async def render_yaml(body: DocBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    """JSON from the visual editor → canonical YAML (key order kept; comments are not)."""
    if len(json.dumps(body.doc, default=str).encode("utf-8")) > _MAX_DOC_BYTES:
        raise HTTPException(status_code=413, detail="workflow too large")
    text = yaml.safe_dump(body.doc, sort_keys=False, allow_unicode=True, default_flow_style=False, width=100)
    return {"yaml": text, "errors": svc.validate(text)}


@router.post("/validate")
async def validate(body: YamlBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    errs = svc.validate(body.yaml)
    return {"ok": not errs, "errors": errs}


def _tool_specs(request: Request) -> list[tuple[str, str, dict[str, Any]]]:
    agent = getattr(request.app.state, "agent", None)
    reg = getattr(getattr(agent, "_loom", None), "_tools", None)
    out: list[tuple[str, str, dict[str, Any]]] = []
    for name, h in (getattr(reg, "_handlers", None) or {}).items():
        spec = getattr(h, "tool", None)
        if spec is not None:
            out.append((str(name), str(getattr(spec, "description", "") or ""), getattr(spec, "parameters", None) or {}))
    return out


@router.get("/connectors")
async def connectors(request: Request, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    mgr = getattr(request.app.state, "mcp_manager", None)
    servers = {n: bool(mgr.is_connected(n)) for n in getattr(mgr, "server_names", [])} if mgr else {}
    return build_catalog(_tool_specs(request), getattr(mgr, "_cached_handlers", []) if mgr else [], servers)


@router.get("/triggers/catalog")
async def triggers_catalog(svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    return {"triggers": TRIGGERS}


@router.get("/runs/{run_id}")
async def run_status(run_id: str, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    try:
        return svc.status(run_id, outputs=True)
    except KeyError:
        raise HTTPException(status_code=404, detail="run not found") from None


@router.post("/runs/{run_id}/resume")
async def resume_run(run_id: str, body: ResumeBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    try:
        return await svc.resume(run_id, body.answer)
    except KeyError:
        raise HTTPException(status_code=404, detail="run not found") from None


@router.get("/{wid}")
async def get_workflow(wid: str, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    try:
        text = svc.get_text(wid)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="workflow not found") from None
    st = svc.store.get_state(wid)
    webhook = f"/webhook/{st['webhook_token']}" if st["webhook_token"] else None
    return {
        "id": wid, "yaml": text, "enabled": st["enabled"], "webhook_path": webhook,
        "graph": _graph(text), "runs": svc.store.list_runs(wid, limit=20),
    }


@router.put("/{wid}")
async def save_workflow(wid: str, body: YamlBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    try:
        wf = svc.save(wid, body.yaml)
    except ManifestError as e:
        raise HTTPException(status_code=422, detail={"errors": e.errors}) from None
    return {"ok": True, "id": wf.id, "graph": _graph(body.yaml)}


@router.delete("/{wid}")
async def delete_workflow(wid: str, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    try:
        svc.delete(wid)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="workflow not found") from None
    return {"ok": True}


@router.post("/{wid}/enable")
async def enable(wid: str, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    return await _toggle(svc, wid, True)


@router.post("/{wid}/disable")
async def disable(wid: str, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    return await _toggle(svc, wid, False)


async def _toggle(svc: WorkflowService, wid: str, on: bool) -> dict[str, Any]:
    try:
        st = svc.set_enabled(wid, on)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="workflow not found") from None
    except ManifestError as e:
        raise HTTPException(status_code=422, detail={"errors": e.errors}) from None
    token = st["webhook_token"]
    return {"enabled": st["enabled"], "webhook_path": f"/webhook/{token}" if token else None}


@router.post("/{wid}/webhook/rotate")
async def rotate_webhook(wid: str, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    try:
        token = svc.rotate_webhook(wid)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="workflow not found") from None
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return {"webhook_path": f"/webhook/{token}"}


@router.post("/{wid}/run")
async def run_workflow(wid: str, body: RunBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    try:
        trigger: dict[str, Any] = {"type": "manual", "input": body.input}
        if body.event is not None:
            trigger["event"] = body.event
        if body.body is not None:
            trigger["body"] = body.body
        return await svc.run(wid, trigger, test=body.test)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="workflow not found") from None
    except ManifestError as e:
        raise HTTPException(status_code=422, detail={"errors": e.errors}) from None


def _sample_trigger(body: StageTestBody, *, explicit_only: bool = False) -> dict[str, Any]:
    """Trigger data from a test body; with ``explicit_only`` just the fields the client sent."""
    trigger: dict[str, Any] = {}
    if "input" in body.model_fields_set or not explicit_only:
        trigger["input"] = body.input
    if body.event is not None:
        trigger["event"] = body.event
    if body.body is not None:
        trigger["body"] = body.body
    return trigger


@router.post("/{wid}/trigger/test")
async def test_trigger(wid: str, body: StageTestBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    """Run only the trigger: records its sample data so steps can be built and executed one by one."""
    try:
        return await svc.run_trigger(wid, _sample_trigger(body))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="workflow not found") from None
    except ManifestError as e:
        raise HTTPException(status_code=422, detail={"errors": e.errors}) from None


@router.post("/{wid}/stages/{sid}/test")
async def test_stage(wid: str, sid: str, body: StageTestBody, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    """Run a single stage in isolation (upstream outputs come from the stages' `pin` data)."""
    try:
        trigger = _sample_trigger(body, explicit_only=bool(body.from_run))
        return await svc.run_stage(wid, sid, trigger, from_run=body.from_run)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="workflow not found") from None
    except KeyError:
        raise HTTPException(status_code=404, detail="stage not found") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except ManifestError as e:
        raise HTTPException(status_code=422, detail={"errors": e.errors}) from None


@router.get("/{wid}/runs")
async def list_runs(wid: str, svc: WorkflowService = Depends(_svc)) -> dict[str, Any]:
    return {"runs": svc.store.list_runs(wid, limit=50)}
