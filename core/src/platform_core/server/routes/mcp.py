# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""MCP server management API routes.

Provides read-only status, reconnect/refresh endpoints for connected
MCP servers, and access to MCP resources and prompt templates.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from ... import mcp_config_ops as ops
from ...connections import overlay
from ...mcp_oauth import McpNeedsAuth

log = logging.getLogger(__name__)

router = APIRouter(prefix="/mcp", tags=["mcp"])


def _get_manager(request: Request) -> Any:
    mgr = getattr(request.app.state, "mcp_manager", None)
    if mgr is None:
        raise HTTPException(status_code=503, detail="MCP not configured")
    return mgr


@router.get("/recommended")
async def recommended_servers() -> dict[str, Any]:
    """Curated MCP suggestions (single source: the workflows connectors catalog).

    Deliberately independent of the manager: this must answer even when no MCP
    server is configured yet — that is exactly when it is most useful.
    """
    from ...workflows.connectors import RECOMMENDED_MCP

    return {"recommended": RECOMMENDED_MCP}


@router.get("/servers")
async def list_servers(request: Request) -> list[dict[str, Any]]:
    mgr = _get_manager(request)
    out: list[dict[str, Any]] = []
    for name in mgr.server_names:
        connected = mgr.is_connected(name)
        auth = getattr(mgr._configs.get(name), "auth", "none")
        entry: dict[str, Any] = {
            "name": name,
            "managed": overlay.is_managed(name),  # admin-defined (Admin > Connections): read-only here
            "connected": connected,
            "auth": auth,
            "needs_auth": auth == "oauth" and not connected,
        }
        if connected:
            cached = getattr(mgr, "_cached_handlers", [])
            tools = [h for h in cached if h.namespace == name or (name and h.tool.name.startswith(f"{name}__"))]
            entry["tool_count"] = len(tools)
            entry["tools"] = [h.tool.name for h in tools]
            entry["tool_specs"] = [  # additive: schemas for editors (names above stay as they were)
                {"name": h.tool.name, "description": h.tool.description, "parameters": h.tool.parameters}
                for h in tools
            ]
        out.append(entry)
    return out


@router.post("/servers/{server_name}/reconnect")
async def reconnect_server(server_name: str, request: Request) -> dict[str, Any]:
    mgr = _get_manager(request)
    try:
        await mgr.reconnect(server_name)
        tool_reg = getattr(request.app.state.agent._loom, "_tools", None)
        if tool_reg is not None:
            try:
                from ...mcp_lifecycle import refresh_mcp_tools
                await refresh_mcp_tools(mgr, tool_reg)
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e)) from e
        return {"ok": True, "server": server_name, "connected": True}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except McpNeedsAuth as e:
        # 409, not 401: the gateway may read 401 as an expired session.
        raise HTTPException(status_code=409, detail=str(e)) from e
    except Exception as e:
        log.exception("[mcp] reconnect failed for %r", server_name)
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/refresh")
async def refresh_all_tools(request: Request) -> dict[str, Any]:
    mgr = _get_manager(request)
    tool_reg = getattr(request.app.state.agent._loom, "_tools", None)
    if tool_reg is None:
        raise HTTPException(status_code=503, detail="tool registry not available")
    from ...mcp_lifecycle import refresh_mcp_tools
    try:
        handlers = await refresh_mcp_tools(mgr, tool_reg)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return {"ok": True, "tool_count": len(handlers), "servers": mgr.connected_servers}


async def hot_reload(request: Request) -> dict[str, Any]:
    """Hot-reload MCP servers from the current config (no restart needed).

    Stops the old manager, re-reads config, builds a new manager,
    connects all servers, and registers tools into the live registry.
    Raises HTTPException on failure.
    """
    agent = getattr(request.app.state, "agent", None)
    tool_reg = getattr(agent._loom, "_tools", None) if agent else None
    if tool_reg is None:
        raise HTTPException(status_code=503, detail="agent or tool registry not available")

    from ...config_file import load as load_config
    from ...mcp_lifecycle import build_mcp_manager, start_mcp, stop_mcp

    try:
        cfg = load_config()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"config load failed: {e}") from e

    old_mgr = getattr(request.app.state, "mcp_manager", None)

    new_mgr = build_mcp_manager(cfg)
    if new_mgr is None:
        if old_mgr is not None:
            try:
                old_handlers = getattr(old_mgr, "_cached_handlers", [])
                for h in old_handlers:
                    try:
                        tool_reg.unregister(h.tool.name)
                    except Exception:
                        pass
                await stop_mcp(old_mgr)
            except Exception:
                log.exception("[mcp] failed to stop old manager during reload")
            request.app.state.mcp_manager = None
        return {"ok": True, "tool_count": 0, "servers": [], "message": "no servers configured"}

    if old_mgr is not None:
        old_handlers = getattr(old_mgr, "_cached_handlers", [])
        for h in old_handlers:
            try:
                tool_reg.unregister(h.tool.name)
            except Exception:
                pass
        try:
            await stop_mcp(old_mgr)
        except Exception:
            log.exception("[mcp] failed to stop old manager during reload")

    try:
        agent_obj = agent if agent else None
        handlers = await start_mcp(new_mgr, tool_reg, agent=agent_obj)
        request.app.state.mcp_manager = new_mgr
        log.info("[mcp] reload: %d servers, %d tools", len(new_mgr.connected_servers), len(handlers))
        return {
            "ok": True,
            "tool_count": len(handlers),
            "servers": new_mgr.connected_servers,
        }
    except Exception as e:
        log.exception("[mcp] reload failed during connect")
        request.app.state.mcp_manager = None
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/reload")
async def reload_mcp(request: Request) -> dict[str, Any]:
    """Apply the current config.toml without a restart."""
    return await hot_reload(request)


@router.get("/resources")
async def list_resources(request: Request) -> list[dict[str, Any]]:
    mgr = _get_manager(request)
    try:
        return await mgr.all_resource_specs()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/resources/{server_name}")
async def read_resource(server_name: str, uri: str, request: Request) -> dict[str, Any]:
    mgr = _get_manager(request)
    try:
        content = await mgr.read_resource(server_name, uri)
        return {"ok": True, "content": content, "server": server_name, "uri": uri}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/prompts")
async def list_prompts(request: Request) -> list[dict[str, Any]]:
    mgr = _get_manager(request)
    try:
        return await mgr.all_prompt_specs()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/prompts/{server_name}/{prompt_name}")
async def render_prompt(
    server_name: str,
    prompt_name: str,
    request: Request,
) -> dict[str, Any]:
    mgr = _get_manager(request)
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    args = body.get("arguments") if isinstance(body, dict) else None
    try:
        content = await mgr.get_prompt(server_name, prompt_name, args)
        return {"ok": True, "content": content, "server": server_name, "prompt": prompt_name}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/app/{server_name}")
async def fetch_app_resource(server_name: str, uri: str, request: Request) -> dict[str, Any]:
    """Fetch an MCP App HTML resource from a connected server."""
    mgr = _get_manager(request)
    try:
        content = await mgr.read_resource(server_name, uri)
        return {"ok": True, "html": content, "server": server_name, "uri": uri}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/tools")
async def list_tools(request: Request) -> list[dict[str, Any]]:
    """Return all registered MCP tools + internal nexus tools with their meta (including resourceUri)."""
    out: list[dict[str, Any]] = []

    # MCP server tools
    mgr = getattr(request.app.state, "mcp_manager", None)
    if mgr is not None:
        cached = getattr(mgr, "_cached_handlers", [])
        for h in cached:
            entry: dict[str, Any] = {
                "name": h.tool.name,
                "description": h.tool.description,
                "parameters": h.tool.parameters,
            }
            if h.meta:
                entry["meta"] = h.meta
            out.append(entry)

    # Internal nexus tools with meta (skip what the MCP loop above already listed: REST API
    # connection tools carry meta and are registered too, so they would appear twice)
    listed = {e["name"] for e in out}
    agent = getattr(request.app.state, "agent", None)
    tool_reg = getattr(agent._loom, "_tools", None) if agent else None
    if tool_reg is not None:
        for name in tool_reg._handlers:
            handler = tool_reg._handlers[name]
            spec = handler.tool if hasattr(handler, "tool") else None
            if spec is None:
                continue
            meta = getattr(spec, "meta", None)
            if not meta or spec.name in listed:
                continue
            entry = {
                "name": spec.name,
                "description": spec.description,
                "meta": meta,
                "server_name": "nexus",
            }
            out.append(entry)

    return out


@router.post("/call-tool")
async def call_tool(request: Request) -> dict[str, Any]:
    """Call a tool on a connected MCP server or internal nexus tool directly (for iframe callbacks)."""
    body = await request.json()
    server_name = body.get("server_name", "")
    tool_name = body.get("tool_name", "")
    arguments = body.get("arguments") or {}
    if not tool_name:
        raise HTTPException(status_code=400, detail="tool_name is required")

    # Internal nexus tools
    if server_name == "nexus":
        agent = getattr(request.app.state, "agent", None)
        tool_reg = getattr(agent._loom, "_tools", None) if agent else None
        if tool_reg is None:
            raise HTTPException(status_code=503, detail="agent or tool registry not available")
        try:
            result = await tool_reg.dispatch(tool_name, arguments)
            return {
                "ok": True,
                "text": result.to_text(),
                "is_error": result.is_error,
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e)) from e

    # MCP server tools
    if not server_name:
        raise HTTPException(status_code=400, detail="server_name is required")
    mgr = _get_manager(request)
    try:
        client = mgr._clients.get(server_name)
        if client is None:
            raise HTTPException(status_code=404, detail=f"Server {server_name!r} not connected")
        result = await client.call_tool(tool_name, arguments)
        return {
            "ok": True,
            "text": result.to_text(),
            "is_error": result.is_error,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/internal-resource")
async def fetch_internal_resource(uri: str) -> dict[str, Any]:
    """Resolve a ``ui://nexus/*`` URI and return self-contained HTML."""
    if not uri or not uri.startswith("ui://nexus/"):
        raise HTTPException(status_code=400, detail="uri must start with ui://nexus/")
    from ...mcp_resources import resolve

    try:
        html_content = resolve(uri)
        return {"ok": True, "html": html_content, "uri": uri}
    except Exception as e:
        log.exception("internal resource failed for %r", uri)
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/test")
async def test_mcp_connection(request: Request) -> dict[str, Any]:
    """Test a single MCP server config by connecting, listing tools, then disconnecting.

    Accepts a JSON body with the server configuration. Does NOT persist anything.
    """
    body = await request.json()
    try:
        from ...config_file import load as load_config
        from ...mcp_lifecycle import test_mcp_connection as _test

        if isinstance(body, dict):
            body = ops.unmask_body(body, load_config().mcp.servers.get(str(body.get("name", ""))))
        return await _test(body)
    except Exception as e:
        return {"ok": False, "error": str(e), "tool_count": 0, "tools": []}


# --------------------------------------------------------------------------
# Config management (register / edit / remove servers from the UI)
# --------------------------------------------------------------------------
# The worker has no per-route admin guard (the gateway owns authorization and
# ``PATCH /config`` is equally unguarded), so these follow the same model.


async def _apply(request: Request) -> dict[str, Any]:
    """Hot-reload after a config change; a reload failure never hides the save."""
    try:
        return {"reloaded": True, **await hot_reload(request)}
    except HTTPException as e:
        return {"reloaded": False, "reload_error": e.detail}


def _refuse_managed(name: str) -> None:
    if overlay.is_managed(name):
        raise HTTPException(status_code=409, detail="managed by your admin (Admin > Connections)")


def _entry_or_404(cfg: Any, name: str) -> Any:
    entry = cfg.mcp.servers.get(name)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"Unknown MCP server: {name!r}")
    return entry


@router.get("/config")
async def get_config() -> dict[str, Any]:
    from ...config_file import load as load_config

    servers = load_config().mcp.servers
    return {"servers": {n: ops.mask_entry(e) for n, e in servers.items()}, "mask": ops.MASK}


@router.put("/config/{name}")
async def put_config(name: str, request: Request) -> dict[str, Any]:
    from ...config_file import load as load_config, save as save_config

    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="body must be an object")
    _refuse_managed(name)
    cfg = load_config()
    try:
        entry = ops.prepare_entry(name, body, cfg.mcp.servers.get(name))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    cfg.mcp.servers[name] = entry
    save_config(cfg)
    return {"ok": True, "name": name, "entry": ops.mask_entry(entry), **await _apply(request)}


@router.delete("/config/{name}")
async def delete_config(name: str, request: Request) -> dict[str, Any]:
    from ... import secrets
    from ...config_file import load as load_config, save as save_config
    from ...mcp_oauth import clear as clear_oauth

    _refuse_managed(name)
    cfg = load_config()
    entry = _entry_or_404(cfg, name)
    del cfg.mcp.servers[name]
    save_config(cfg)
    for ref in ops.referenced_secrets(name, entry):
        secrets.delete(ref)
    clear_oauth(name)
    return {"ok": True, "name": name, **await _apply(request)}


@router.patch("/config/{name}/enabled")
async def set_enabled(name: str, request: Request) -> dict[str, Any]:
    from ...config_file import load as load_config, save as save_config

    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        raise HTTPException(status_code=422, detail="body must be {\"enabled\": bool}")
    _refuse_managed(name)
    cfg = load_config()
    _entry_or_404(cfg, name).enabled = body["enabled"]
    save_config(cfg)
    return {"ok": True, "name": name, "enabled": body["enabled"], **await _apply(request)}


@router.post("/import")
async def import_servers(request: Request) -> dict[str, Any]:
    """Preview a pasted ``{"mcpServers": {...}}`` (Claude Desktop/Cursor/VS Code)."""
    from ...config_file import load as load_config

    try:
        rows = ops.convert_mcp_servers(await request.json())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    existing = load_config().mcp.servers
    for row in rows:
        row["exists"] = row["name"] in existing
    return {"servers": rows}


# --------------------------------------------------------------------------
# OAuth for hosted servers
# --------------------------------------------------------------------------


@router.post("/oauth/{name}/start")
async def oauth_start(name: str, request: Request) -> dict[str, Any]:
    """Begin the browser authorization. Body: ``{"redirect_base": "<origin>"}``.

    ``redirect_base`` is the public origin the *browser* uses (the gateway):
    the worker only sees the gateway's loopback hop, so it cannot derive it.
    """
    from ...config_file import load as load_config
    from ...mcp_lifecycle import server_config_from_entry
    from ...mcp_oauth import start_flow

    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    base = str((body or {}).get("redirect_base") or str(request.base_url)).rstrip("/")
    # admin-defined (managed) servers authorize per user too: tokens are keyed by name in this home
    entry = overlay.mcp_entries().get(name) or _entry_or_404(load_config(), name)
    if entry.auth != "oauth" or entry.transport == "stdio" or not entry.url:
        raise HTTPException(status_code=422, detail="server is not configured for oauth")
    try:
        return await start_flow(name, server_config_from_entry(name, entry), f"{base}/api/mcp/oauth/callback")
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as e:  # noqa: BLE001
        # Safety net: a CancelledError/BaseExceptionGroup from the SDK must reach the
        # UI as a readable 502, never as an opaque 500. Control flow still propagates.
        log.warning("[mcp] oauth start failed for %r: %s", name, e)
        raise HTTPException(status_code=502, detail=str(e) or type(e).__name__) from e


def _callback_page(ok: bool, name: str, error: str = "") -> HTMLResponse:
    import html
    import json

    msg = {"type": "mcp-oauth", "ok": ok, "name": name, "error": error}
    text = html.escape(f"{name}: connected. You can close this window." if ok else f"Authorization failed: {error}")
    page = (
        "<!doctype html><meta charset=utf-8><title>MCP</title>"
        f"<p style='font-family:sans-serif'>{text}</p>"
        "<script>try{window.opener&&window.opener.postMessage("
        f"{json.dumps(msg).replace('<', '\\u003c')},window.location.origin)}}catch(e){{}}"
        f"setTimeout(function(){{window.close()}},{600 if ok else 4000})</script>"
    )
    return HTMLResponse(page, status_code=200 if ok else 400, headers={"Cache-Control": "no-store"})


@router.get("/oauth/callback")
async def oauth_callback(
    request: Request, code: str | None = None, state: str | None = None, error: str | None = None
) -> HTMLResponse:
    from ...mcp_oauth import complete_flow

    if not state:
        return _callback_page(False, "", "missing state")
    try:
        name = await complete_flow(state, code, error)
    except KeyError:
        return _callback_page(False, "", "unknown or expired authorization request")
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as e:  # noqa: BLE001
        # Same safety net as oauth_start: readable failure, no swallowed control flow.
        log.warning("[mcp] oauth callback failed: %s", e)
        return _callback_page(False, "", str(e) or type(e).__name__)

    # Tokens are stored: bring the server online in the live manager.
    try:
        mgr = getattr(request.app.state, "mcp_manager", None)
        if mgr is not None and name in mgr.server_names:
            await mgr.reconnect(name)
            tool_reg = getattr(request.app.state.agent._loom, "_tools", None)
            if tool_reg is not None:
                from ...mcp_lifecycle import refresh_mcp_tools

                await refresh_mcp_tools(mgr, tool_reg)
        else:
            await hot_reload(request)
    except Exception as e:  # noqa: BLE001
        log.warning("[mcp] reconnect after oauth failed for %r: %s", name, e)
        return _callback_page(False, name, f"authorized, but reconnect failed: {e}")
    return _callback_page(True, name)
