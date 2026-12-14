"""Despacho da tool ``socket`` no gateway (nunca no worker).

Chamado por ``relay.bridge_dispatch``. Request/response num único call:
resolve → valida contra a allowlist do grupo → conecta no IP validado →
envia → lê (até ``until``, EOF, ``read_bytes`` ou timeout) → fecha → audita.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import socket as _socket
import ssl
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi.responses import JSONResponse

from .socket_policy import SocketPolicy, allowed_entry, ip_permitted

Resolver = Callable[[str, int], Awaitable[list[str]]]

_inflight: dict[str, int] = defaultdict(int)


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "type": code, "message": message}}, status_code=status
    )


async def default_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=_socket.SOCK_STREAM)
    seen: list[str] = []
    for info in infos:
        ip = str(info[4][0])
        if ip not in seen:
            seen.append(ip)
    return seen


class _UdpCollector(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.fut: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

    def datagram_received(self, data: bytes, addr: Any) -> None:
        if not self.fut.done():
            self.fut.set_result(data)

    def error_received(self, exc: Exception) -> None:
        if not self.fut.done():
            self.fut.set_exception(exc)


async def _tcp(
    ip: str, port: int, host: str, payload: bytes, until: bytes | None,
    max_bytes: int, timeout_s: float, use_tls: bool,
) -> tuple[bytes, bool, bool]:
    """→ (dados, truncated, timed_out)."""
    ctx = ssl.create_default_context() if use_tls else None
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(ip, port, ssl=ctx, server_hostname=host if use_tls else None),
        timeout=timeout_s,
    )
    buf = bytearray()
    truncated = timed_out = False
    try:
        if payload:
            writer.write(payload)
            await asyncio.wait_for(writer.drain(), timeout=timeout_s)
        deadline = time.monotonic() + timeout_s
        while len(buf) < max_bytes:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            try:
                chunk = await asyncio.wait_for(reader.read(min(4096, max_bytes - len(buf))), remaining)
            except asyncio.TimeoutError:
                timed_out = True
                break
            if not chunk:
                break
            buf += chunk
            if until and until in buf:
                break
        else:
            truncated = True
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
    return bytes(buf), truncated, timed_out


async def _udp(
    ip: str, port: int, payload: bytes, max_bytes: int, timeout_s: float
) -> tuple[bytes, bool, bool]:
    loop = asyncio.get_running_loop()
    transport, proto = await loop.create_datagram_endpoint(
        _UdpCollector, remote_addr=(ip, port)
    )
    try:
        transport.sendto(payload)
        try:
            data = await asyncio.wait_for(proto.fut, timeout=timeout_s)
        except asyncio.TimeoutError:
            return b"", False, True
    finally:
        transport.close()
    return data[:max_bytes], len(data) > max_bytes, False


async def server_socket(
    *,
    store: Any,
    user: dict[str, Any],
    policy: SocketPolicy,
    args: dict[str, Any],
    resolver: Resolver | None = None,
) -> JSONResponse:
    host = args.get("host")
    if not isinstance(host, str) or not host.strip():
        return _err(400, "invalid_request", "`host` é obrigatório")
    host = host.strip().lower().rstrip(".")
    try:
        port = int(args.get("port"))
    except (TypeError, ValueError):
        return _err(400, "invalid_request", "`port` deve ser número")
    if not 1 <= port <= 65535:
        return _err(400, "invalid_request", "`port` fora de 1-65535")
    protocol = str(args.get("protocol") or "tcp").lower()
    if protocol not in ("tcp", "udp"):
        return _err(400, "invalid_request", "`protocol` deve ser tcp ou udp")
    if protocol == "udp" and args.get("tls"):
        return _err(400, "invalid_request", "`tls` só vale para tcp")

    try:
        if args.get("send_base64"):
            payload = base64.b64decode(str(args["send_base64"]), validate=True)
        else:
            payload = str(args.get("send") or "").encode("utf-8")
        until = str(args["until"]).encode("utf-8") if args.get("until") else None
        timeout_s = min(float(args.get("timeout_s") or policy.timeout_s), policy.timeout_s)
        max_bytes = min(int(args.get("read_bytes") or policy.max_bytes), policy.max_bytes)
    except (TypeError, ValueError):
        return _err(400, "invalid_request", "argumentos inválidos (send_base64/timeout_s/read_bytes)")
    if len(payload) > policy.max_bytes:
        return _err(400, "invalid_request", "`send` excede o limite do plano")

    user_id = str(user["id"])
    op_id = uuid.uuid4().hex
    started = time.monotonic()

    def audit(status: str, ip: str = "", sent: int = 0, received: int = 0) -> None:
        store.insert_socket_audit(
            user_id=user_id, op_id=op_id, host=host, port=port, protocol=protocol, ip=ip,
            status=status, duration_ms=int((time.monotonic() - started) * 1000),
            bytes_out=sent, bytes_in=received,
        )

    entry = allowed_entry(policy, host, port)
    if entry is None:
        audit("denied")
        return _err(
            403, "destination_not_allowed",
            f"{host}:{port} não está na allowlist de sockets do seu grupo — peça ao administrador",
        )
    try:
        literal = str(ipaddress.ip_address(host))
        candidates = [literal]
    except ValueError:
        try:
            candidates = await (resolver or default_resolver)(host, port)
        except Exception as exc:
            audit("resolve_failed")
            return _err(502, "resolve_failed", f"não foi possível resolver {host}: {exc}")
    ip = next((c for c in candidates if ip_permitted(c, entry)), None)
    if ip is None:
        audit("blocked_ip")
        return _err(
            403, "destination_blocked",
            f"{host} resolve para endereço não público; só liberado se o IP constar literalmente na allowlist",
        )

    if _inflight[user_id] >= policy.max_concurrent:
        audit("busy")
        return _err(429, "busy", "limite de sockets simultâneos atingido")
    _inflight[user_id] += 1
    try:
        if protocol == "tcp":
            data, truncated, timed_out = await _tcp(
                ip, port, host, payload, until, max_bytes, timeout_s, bool(args.get("tls"))
            )
        else:
            data, truncated, timed_out = await _udp(ip, port, payload, max_bytes, timeout_s)
    except (OSError, asyncio.TimeoutError, ssl.SSLError) as exc:
        audit("failed", ip, len(payload))
        return _err(502, "connect_failed", f"falha ao conectar em {host}:{port}: {exc or type(exc).__name__}")
    finally:
        _inflight[user_id] -= 1
        if _inflight[user_id] <= 0:
            _inflight.pop(user_id, None)

    audit("timeout" if timed_out and not data else "ok", ip, len(payload), len(data))
    return JSONResponse(
        {
            "ok": True,
            "call_id": op_id,
            "result": {
                "connected": True,
                "protocol": protocol,
                "resolved_ip": ip,
                "bytes_sent": len(payload),
                "bytes_received": len(data),
                "data": data.decode("utf-8", errors="replace"),
                "data_base64": base64.b64encode(data).decode("ascii"),
                "truncated": truncated,
                "timed_out": timed_out,
                "duration_ms": int((time.monotonic() - started) * 1000),
            },
        },
        status_code=200,
    )
