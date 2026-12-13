"""Relay hub — WS /relay/ws + roteamento worker→satélite (bridge protocol v1).

Contrato: docs/bridge-protocol.md — protocol_version em TODA mensagem,
frames aditivos dentro do major, falhar alto (nunca degradação silenciosa).
Estado do hub é volto em memória: sem conexão ⇒ device_offline (a fila de
pendências é o slice 2b, no stub de presença).
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as _dt
import json
import uuid
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from .security import sha256_hex

PROTOCOL_VERSION = 1

# Mutabilidade por tool (bridge §7 — catálogo marca; leitura = False)
TOOL_MUTABILITY: dict[str, bool] = {
    "terminal": True,
    "browser": True,
    "page": False,
    "site_credentials": True,
    "agent_delegate": True,
    "delegate_status": False,
    "acp_call": True,
}


def _now_iso() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat()


def _frame(type_: str, **fields: Any) -> str:
    return json.dumps(
        {
            "protocol_version": PROTOCOL_VERSION,
            "type": type_,
            "msg_id": uuid.uuid4().hex,
            "ts": _now_iso(),
            **fields,
        }
    )


class BridgeOffline(Exception):
    code = "device_offline"


class BridgeTimeout(Exception):
    code = "timeout"


class RelayHub:
    """Conexões vivas + futures de tool_call em voo. Volátil por design."""

    def __init__(self, catalog_tools: list[str]) -> None:
        self.catalog_tools = catalog_tools
        self._conns: dict[str, WebSocket] = {}
        self._user_of: dict[str, str] = {}
        self._pending: dict[str, asyncio.Future] = {}

    # --- conexões -------------------------------------------------------
    def connect(self, device_id: str, user_id: str, ws: WebSocket) -> None:
        old = self._conns.get(device_id)
        self._conns[device_id] = ws
        self._user_of[device_id] = user_id
        if old is not None and old is not ws:
            with contextlib.suppress(Exception):
                asyncio.create_task(
                    self._send(
                        old,
                        _frame(
                            "error",
                            code="device_replaced",
                            message="nova conexão do mesmo device",
                        ),
                    )
                )

    def disconnect(self, device_id: str, ws: WebSocket) -> None:
        if self._conns.get(device_id) is ws:
            self._conns.pop(device_id, None)
            self._user_of.pop(device_id, None)

    def user_devices_connected(self, user_id: str) -> list[str]:
        return [d for d, u in self._user_of.items() if u == user_id]

    # --- dispatch (worker → satélite) --------------------------------------
    async def dispatch(
        self, user_id: str, tool: str, args: dict[str, Any], timeout_ms: int
    ) -> dict[str, Any]:
        devices = self.user_devices_connected(user_id)
        if not devices:
            raise BridgeOffline()
        device_id = devices[0]
        call_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[call_id] = fut
        try:
            await self._send(
                self._conns[device_id],
                _frame(
                    "tool_call",
                    call_id=call_id,
                    tool=tool,
                    args=args,
                    timeout_ms=timeout_ms,
                    mutable=TOOL_MUTABILITY.get(tool, True),
                ),
            )
            result = await asyncio.wait_for(fut, timeout=timeout_ms / 1000.0)
            return result
        except asyncio.TimeoutError:
            raise BridgeTimeout() from None
        finally:
            self._pending.pop(call_id, None)

    # --- frames do satélite --------------------------------------------------
    async def handle_incoming(self, device_id: str, raw: str, ws: WebSocket) -> None:
        try:
            frame = json.loads(raw)
            if not isinstance(frame, dict):
                raise ValueError("not an object")
        except Exception:
            await self._send(
                ws, _frame("error", code="bad_frame", message="frame não é JSON objeto")
            )
            return
        if frame.get("protocol_version") != PROTOCOL_VERSION:
            await self._send(
                ws,
                _frame(
                    "error",
                    code="protocol_mismatch",
                    message=f"protocol_version suportada: {PROTOCOL_VERSION}",
                ),
            )
            return
        ftype = frame.get("type")
        if ftype == "tool_result":
            fut = self._pending.pop(frame.get("call_id"), None)
            if fut is not None and not fut.done():
                fut.set_result(frame)
        elif ftype == "ping":
            await self._send(ws, _frame("pong"))
        elif ftype == "hello":
            await self._send(
                ws,
                _frame(
                    "hello_ack",
                    supported_protocol_versions=[PROTOCOL_VERSION],
                    pending_count=0,
                    server_time=_now_iso(),
                ),
            )
            await self._send(ws, self._catalog_frame())
        elif ftype in ("pong",):
            return
        else:
            # aditivo dentro do major: no-op com aviso (bridge §3)
            print(f"relay: frame desconhecido ignorado: {ftype!r}", flush=True)

    def _catalog_frame(self) -> str:
        return _frame(
            "catalog",
            catalog_version="1",
            tools=[
                {
                    "name": t,
                    "schema": {},
                    "mutable": TOOL_MUTABILITY.get(t, True),
                    "timeout_ms_default": 600000,
                }
                for t in self.catalog_tools
            ],
        )

    async def _send(self, ws: WebSocket, text: str) -> None:
        with contextlib.suppress(Exception):
            await ws.send_text(text)


router = APIRouter()


@router.websocket("/relay/ws")
async def relay_ws(ws: WebSocket) -> None:
    platform = ws.app.state.platform
    token = ws.query_params.get("token", "")
    if not token:
        auth = ws.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    device = platform.store.get_active_device_by_token_hash(sha256_hex(token)) if token else None
    if device is None:
        await ws.close(code=4401)  # unauthorized — antes do accept
        return
    hub = platform.relay_hub
    await ws.accept()
    device_id = str(device["device_id"])
    hub.connect(device_id, str(device["user_id"]), ws)
    try:
        while True:
            raw = await ws.receive_text()
            await hub.handle_incoming(device_id, raw, ws)
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(device_id, ws)


@router.post("/internal/bridge/dispatch")
async def bridge_dispatch(request: Request) -> JSONResponse:
    """Worker → gateway → satélite. Auth = token efêmero de instância."""
    from .llm_proxy import _instance_handle

    platform = request.app.state.platform
    handle, auth_error = _instance_handle(request)
    if auth_error is not None:
        return auth_error
    try:
        body = await request.json()
    except Exception:
        return _err(400, "invalid_request", "corpo não é JSON")
    tool = body.get("tool")
    if not tool:
        return _err(400, "invalid_request", "campo 'tool' obrigatório")
    args = body.get("args") or {}
    if not isinstance(args, dict):
        return _err(400, "invalid_request", "'args' deve ser objeto")
    timeout_ms = int(body.get("timeout_ms") or 600000)
    try:
        result = await platform.relay_hub.dispatch(handle.user_id, str(tool), args, timeout_ms)
    except BridgeOffline:
        return _err(409, "device_offline", "nenhum satélite conectado para este usuário")
    except BridgeTimeout:
        return _err(504, "timeout", "satélite não respondeu dentro de timeout_ms")
    ok = bool(result.get("ok"))
    payload: dict[str, Any] = {"ok": ok, "call_id": result.get("call_id")}
    if ok:
        payload["result"] = result.get("result")
    else:
        payload["error"] = result.get("error") or {
            "code": "execution_failed",
            "message": "satélite reportou falha",
        }
    return JSONResponse(payload, status_code=200)


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code}}, status_code=status
    )
