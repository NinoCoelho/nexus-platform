# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Stand-in worker for the web e2e: the REAL workflows router + service, fake tools, stub pickers.

Run from `core/`:  uv run python ../web/e2e/wf_server.py <port>.  Never use the real gateway port.
"""
import os, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

tmp = Path(tempfile.mkdtemp(prefix="wfe-"))
vault = tmp / "vault"; vault.mkdir()
os.environ["NEXUS_VAULT_DIR"] = str(vault)
from platform_core.server.routes.workflows import router
from platform_core.workflows import WorkflowStore
from platform_core.workflows.service import WorkflowService

CALLS = []
async def tool_call(name, args):
    CALLS.append((name, args))
    if name == "boom":
        raise RuntimeError("boom exploded")
    return f"ok:{name}"

S = {"type": "object", "properties": {"url": {"type": "string", "title": "URL"}, "method": {"type": "string", "enum": ["GET", "POST"]}}, "required": ["url"]}
P = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
tools = {n: SimpleNamespace(tool=SimpleNamespace(description=d, parameters=p)) for n, d, p in [
    ("http_call", "Make an HTTP request", S), ("vault_read", "Read a note", P), ("vault_write", "Write a note", P), ("boom", "Always fails", {}), ("terminal", "x", {})]}
mcp = SimpleNamespace(server_names=["slack"], is_connected=lambda n: True, _cached_handlers=[
    SimpleNamespace(namespace="slack", meta=None, tool=SimpleNamespace(name="slack__post_message", description="Post", parameters={"type": "object", "properties": {"channel": {"type": "string"}, "text": {"type": "string"}}, "required": ["channel"]}))])

store = WorkflowStore(tmp / "wf.db")
svc = WorkflowService(store, lambda: vault, tool_call=tool_call, allowed=lambda: True)
app = FastAPI()
app.state.workflow_service = svc
app.state.agent = SimpleNamespace(_loom=SimpleNamespace(_tools=SimpleNamespace(_handlers=tools)))
app.state.mcp_manager = mcp
app.include_router(router, prefix="/api")

@app.get("/api/vault/kanban/boards")
def boards(): return {"boards": [{"path": "boards/main.md", "title": "Main board"}]}
@app.get("/api/vault/kanban")
def board(path: str): return {"path": path, "title": "Main board", "lanes": [{"id": "l1", "title": "Todo", "cards": []}, {"id": "l2", "title": "Doing", "cards": []}]}
@app.get("/api/vault/tree")
def tree(): return [{"path": f"inbox/n{i}.md", "type": "file", "size": 1, "mtime": 1} for i in range(3)] + [{"path": "other/x.md", "type": "file", "size": 1, "mtime": 1}]
@app.get("/api/satellite/devices")
def devices(): return []
@app.get("/m365/browse/{what}")
def m365_browse(what: str, item_id: str = "", q: str = ""):
    if q == "down" and CALLS.count("m365-down") == 0:  # the first search fails, the retry works
        CALLS.append("m365-down")
        return JSONResponse({"detail": "x", "code": "m365_unavailable", "params": {"request_id": "req-1"}}, status_code=503)
    if q == "off":
        return JSONResponse({"detail": "x", "code": "m365_not_connected", "params": {}}, status_code=409)
    return {"sites": {"sites": [{"site_id": "S1", "name": "Legal", "link": "https://corp.sharepoint.com/sites/legal"}]},
            "drives": {"drives": [{"drive_id": "b!D1", "name": "Documents"}]}, "drive": {"name": "Documents"},
            "folders": {"folders": [] if item_id == "F2" else [{"item_id": "F2", "name": "2026"}] if item_id else [{"item_id": "F1", "name": "Contracts"}], "truncated": False}}[what]
@app.get("/google/status")
def google_status(): return {"accounts": [{"id": "1", "email": "ana@gmail.com"}, {"id": "2", "email": "ana@corp.com"}]}
@app.get("/google/browse/{what}")
def google_browse(what: str, account: str, drive_id: str = "me", folder_id: str = ""):
    if what == "drives":
        return {"shared_drives": [{"id": "SD1", "name": f"Team of {account}"}]}
    return {"folders": [] if folder_id else [{"id": "G1", "name": "Contracts"}], "truncated": False}
@app.get("/__calls")
def calls(): return CALLS
@app.put("/__seed/{name}")
async def seed(name: str, body: dict):
    svc.save(name, body["yaml"])
    return {"ok": True}
@app.get("/__vault/{name}")
def vfile(name: str):
    p = vault / "workflows" / f"{name}.yaml"
    return {"text": p.read_text(encoding="utf-8") if p.exists() else None}

print("vault", vault, flush=True)
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 18999, log_level="warning")
