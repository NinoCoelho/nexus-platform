# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dispatch of the ``socket`` tool in the gateway (never in the worker).

Called by ``relay.bridge_dispatch``. Request/response in a single call:
resolve → validate against the group's allowlist → connect to the validated IP →
send → read (until ``until``, EOF, ``read_bytes`` or timeout) → close → audit.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import re
import socket as _socket
import ssl
import struct
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi.responses import JSONResponse

from . import dns_wire
from .icmp_ping import IcmpUnavailable
from .icmp_ping import ping as icmp_ping
from .socket_policy import SocketPolicy, allowed_entry, allowed_host_entry, ip_permitted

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
    max_bytes: int, timeout_s: float, use_tls: bool, connect_only: bool = False,
) -> tuple[bytes, bool, bool]:
    """→ (dados, truncated, timed_out)."""
    ctx = ssl.create_default_context() if use_tls else None
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(ip, port, ssl=ctx, server_hostname=host if use_tls else None),
        timeout=timeout_s,
    )
    buf = bytearray()
    truncated = timed_out = False
    if connect_only:  # "TCP ping": only the handshake
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        return b"", False, False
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


MAX_DIALOG_STEPS = 20
SMTP_PORTS = {25, 465, 587, 2525}
_SMTP_BODY = re.compile(r"(?im)^\s*(DATA|BDAT)\b")


def _parse_steps(raw: Any, port: int) -> list[dict[str, Any]] | str:
    """Validates `dialog.steps`; returns the normalized list or the error message."""
    if not isinstance(raw, list) or not raw or len(raw) > MAX_DIALOG_STEPS:
        return f"`dialog.steps` must be a list of 1 to {MAX_DIALOG_STEPS} steps"
    steps: list[dict[str, Any]] = []
    for i, st in enumerate(raw, 1):
        if not isinstance(st, dict):
            return f"step {i}: must be an object"
        try:
            if st.get("send_base64"):
                data = "".join(str(st["send_base64"]).split())
                send = base64.b64decode(data + "=" * (-len(data) % 4), validate=True)
            else:
                send = str(st.get("send") or "").encode("utf-8")
            step = {
                "starttls": st.get("starttls") is True,
                "send": send,
                "until": str(st["until"]).encode("utf-8") if st.get("until") else None,
                "regex": re.compile(str(st["until_regex"]), re.MULTILINE) if st.get("until_regex") else None,
                "idle": min(float(st.get("idle_ms") or 300), 5000) / 1000,
                "timeout": min(float(st["timeout_s"]), 60) if st.get("timeout_s") else None,
            }
        except (TypeError, ValueError, re.error) as exc:
            return f"step {i}: invalid arguments ({exc})"
        if step["regex"] is not None and len(str(st["until_regex"])) > 200:
            return f"step {i}: until_regex too long"
        # Anti-spam: with allow-all, an SMTP dialogue must not deliver a message.
        if port in SMTP_PORTS and _SMTP_BODY.search(send.decode("utf-8", "ignore")):
            return "smtp_data_blocked"
        steps.append(step)
    return steps


async def _dialog(
    ip: str, port: int, host: str, steps: list[dict[str, Any]],
    total_timeout: float, max_bytes: int, use_tls: bool,
) -> dict[str, Any]:
    """One connection, several steps: [send] → read until match/idle → next."""
    ctx = ssl.create_default_context() if use_tls else None
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(ip, port, ssl=ctx, server_hostname=host if use_tls else None),
        timeout=min(total_timeout, 15),
    )
    deadline = time.monotonic() + total_timeout
    results: list[dict[str, Any]] = []
    budget = max_bytes
    closed = False
    try:
        for st in steps:
            if st["starttls"]:
                await writer.start_tls(ssl.create_default_context(), server_hostname=host,
                                       ssl_handshake_timeout=min(total_timeout, 15))
                results.append({"starttls": True, "ok": True})
                continue
            if st["send"]:
                writer.write(st["send"])
                await asyncio.wait_for(writer.drain(), timeout=max(deadline - time.monotonic(), 0.1))
            step_deadline = min(deadline, time.monotonic() + (st["timeout"] or total_timeout))
            buf = bytearray()
            timed_out = truncated = False
            explicit = st["until"] is not None or st["regex"] is not None
            while True:
                if budget - len(buf) <= 0:
                    truncated = True
                    break
                wait = step_deadline - time.monotonic()
                if not explicit and buf:
                    wait = min(wait, st["idle"])  # no marker: ends when idle
                if wait <= 0:
                    timed_out = explicit or not buf
                    break
                try:
                    chunk = await asyncio.wait_for(reader.read(min(4096, budget - len(buf))), wait)
                except asyncio.TimeoutError:
                    timed_out = explicit or not buf
                    break
                if not chunk:
                    closed = True
                    break
                buf += chunk
                if st["until"] is not None and st["until"] in buf:
                    break
                if st["regex"] is not None and st["regex"].search(buf.decode("utf-8", "replace")):
                    break
            budget -= len(buf)
            results.append({
                "sent": st["send"].decode("utf-8", "replace"),
                "received": bytes(buf).decode("utf-8", "replace"),
                "bytes_received": len(buf), "timed_out": timed_out, "truncated": truncated,
            })
            if closed:
                break
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
    return {"steps": results, "closed_by_peer": closed}


async def _dns_tcp(ip: str, port: int, packet: bytes, timeout_s: float) -> bytes:
    """DNS over TCP (RFC 1035 §4.2.2): 2-byte prefix with the size."""
    reader, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout=timeout_s)
    try:
        writer.write(struct.pack(">H", len(packet)) + packet)
        await writer.drain()
        head = await asyncio.wait_for(reader.readexactly(2), timeout=timeout_s)
        return await asyncio.wait_for(reader.readexactly(struct.unpack(">H", head)[0]), timeout=timeout_s)
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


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


MAX_PING_COUNT = 10


async def _server_ping(
    *, store: Any, user: dict[str, Any], policy: SocketPolicy, args: dict[str, Any],
    resolver: Resolver | None, ping_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
) -> JSONResponse:
    req = args.get("ping")
    req = req if isinstance(req, dict) else {}
    host = args.get("host")
    if not isinstance(host, str) or not host.strip():
        return _err(400, "invalid_request", "`host` is required")
    host = host.strip().lower().rstrip(".")
    try:
        count = max(1, min(int(req.get("count") or 4), MAX_PING_COUNT))
        per_reply = min(float(req.get("timeout_s") or 2), 5.0)
    except (TypeError, ValueError):
        return _err(400, "invalid_request", "ping: invalid count/timeout_s")
    user_id = str(user["id"])
    op_id = uuid.uuid4().hex
    started = time.monotonic()

    def audit(status: str, ip: str = "", sent: int = 0, received: int = 0) -> None:
        store.insert_socket_audit(
            user_id=user_id, op_id=op_id, host=host, port=0, protocol="icmp", ip=ip,
            status=status, duration_ms=int((time.monotonic() - started) * 1000),
            bytes_out=sent, bytes_in=received,
        )

    entry = allowed_host_entry(policy, host)
    if entry is None:
        audit("denied")
        return _err(403, "destination_not_allowed",
                    f"{host} is not in your group's socket allowlist — ask the administrator")
    try:
        ipaddress.IPv4Address(host)
        candidates = [host]
    except ValueError:
        try:
            candidates = await (resolver or default_resolver)(host, 0)
        except Exception as exc:
            audit("resolve_failed")
            return _err(502, "resolve_failed", f"could not resolve {host}: {exc}")
    v4 = [c for c in candidates if ":" not in c]
    ip = next((c for c in v4 if ip_permitted(c, entry)), None)
    if ip is None:
        audit("blocked_ip")
        return _err(403, "destination_blocked",
                    f"{host} has no permitted public IPv4 address (ping only supports IPv4; "
                    "private IPs only if listed literally)")
    if _inflight[user_id] >= policy.max_concurrent:
        audit("busy")
        return _err(429, "busy", "concurrent socket limit reached")
    _inflight[user_id] += 1
    try:
        result = await (ping_fn or icmp_ping)(
            ip, count=count, per_reply_timeout=per_reply,
            deadline=time.monotonic() + policy.timeout_s,
        )
    except IcmpUnavailable as exc:
        audit("failed", ip)
        return _err(501, "icmp_unavailable", str(exc))
    finally:
        _inflight[user_id] -= 1
        if _inflight[user_id] <= 0:
            _inflight.pop(user_id, None)
    audit("ok" if result["received"] else "timeout", ip, result["sent"], result["received"])
    return JSONResponse({"ok": True, "call_id": op_id, "result": {"host": host, "ping": result}},
                        status_code=200)


async def server_socket(
    *,
    store: Any,
    user: dict[str, Any],
    policy: SocketPolicy,
    args: dict[str, Any],
    resolver: Resolver | None = None,
    ping_fn: Callable[..., Awaitable[dict[str, Any]]] | None = None,
) -> JSONResponse:
    if args.get("ping") is not None:
        return await _server_ping(store=store, user=user, policy=policy, args=args,
                                  resolver=resolver, ping_fn=ping_fn)
    dns_req = args.get("dns")
    dns_id: int | None = None
    if dns_req is not None:
        # Modo DNS: o servidor monta a pergunta e decodifica a resposta. O
        # destination (resolver:53) goes through the SAME group allowlist.
        if not isinstance(dns_req, dict) or not isinstance(dns_req.get("name"), str):
            return _err(400, "invalid_request", "`dns` must be {name, type?}")
        try:
            packet, dns_id = dns_wire.build_query(dns_req["name"], str(dns_req.get("type") or "MX"))
        except dns_wire.DnsError as exc:
            return _err(400, "invalid_request", str(exc))
        args = {**args, "host": args.get("host") or "8.8.8.8", "port": args.get("port") or 53,
                "protocol": "udp", "send_base64": base64.b64encode(packet).decode("ascii"),
                "send": None, "tls": False}
    host = args.get("host")
    if not isinstance(host, str) or not host.strip():
        return _err(400, "invalid_request", "`host` is required")
    host = host.strip().lower().rstrip(".")
    try:
        port = int(args.get("port"))
    except (TypeError, ValueError):
        return _err(400, "invalid_request", "`port` must be a number")
    if not 1 <= port <= 65535:
        return _err(400, "invalid_request", "`port` out of range 1-65535")
    protocol = str(args.get("protocol") or "tcp").lower()
    if protocol not in ("tcp", "udp"):
        return _err(400, "invalid_request", "`protocol` must be tcp or udp")
    if protocol == "udp" and args.get("tls"):
        return _err(400, "invalid_request", "`tls` only applies to tcp")

    dialog_steps: list[dict[str, Any]] | None = None
    if args.get("dialog") is not None:
        if protocol != "tcp":
            return _err(400, "invalid_request", "`dialog` only applies to tcp")
        d = args["dialog"]
        parsed = _parse_steps(d.get("steps") if isinstance(d, dict) else None, port)
        if parsed == "smtp_data_blocked":
            return _err(403, "smtp_data_blocked",
                        "DATA/BDAT is blocked on SMTP ports: the dialog is for verifying "
                        "(EHLO/MAIL FROM/RCPT TO), not for delivering messages")
        if isinstance(parsed, str):
            return _err(400, "invalid_request", parsed)
        dialog_steps = parsed
    try:
        if args.get("send_base64"):
            # tolerant of spaces/line breaks and missing padding (agents get this wrong)
            raw = "".join(str(args["send_base64"]).split())
            payload = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=True)
        else:
            payload = str(args.get("send") or "").encode("utf-8")
        until = str(args["until"]).encode("utf-8") if args.get("until") else None
        timeout_s = min(float(args.get("timeout_s") or policy.timeout_s), policy.timeout_s)
        max_bytes = min(int(args.get("read_bytes") or policy.max_bytes), policy.max_bytes)
    except (TypeError, ValueError):
        return _err(400, "invalid_request", "invalid arguments (send_base64/timeout_s/read_bytes)")
    if len(payload) > policy.max_bytes:
        return _err(400, "invalid_request", "`send` exceeds the plan limit")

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
            f"{host}:{port} is not in your group's socket allowlist — ask the administrator",
        )
    try:
        literal = str(ipaddress.ip_address(host))
        candidates = [literal]
    except ValueError:
        try:
            candidates = await (resolver or default_resolver)(host, port)
        except Exception as exc:
            audit("resolve_failed")
            return _err(502, "resolve_failed", f"could not resolve {host}: {exc}")
    ip = next((c for c in candidates if ip_permitted(c, entry)), None)
    if ip is None:
        audit("blocked_ip")
        return _err(
            403, "destination_blocked",
            f"{host} resolves to a non-public address; only allowed if the IP is listed literally in the allowlist",
        )

    if _inflight[user_id] >= policy.max_concurrent:
        audit("busy")
        return _err(429, "busy", "concurrent socket limit reached")
    _inflight[user_id] += 1
    dns_result: dict[str, Any] | None = None
    dialog_result: dict[str, Any] | None = None
    try:
        if dialog_steps is not None:
            dialog_result = await _dialog(
                ip, port, host, dialog_steps, timeout_s, max_bytes, bool(args.get("tls"))
            )
            data = "".join(r.get("received", "") for r in dialog_result["steps"]).encode("utf-8")
            truncated = any(r.get("truncated") for r in dialog_result["steps"])
            timed_out = False
        elif protocol == "tcp":
            data, truncated, timed_out = await _tcp(
                ip, port, host, payload, until, max_bytes, timeout_s, bool(args.get("tls")),
                connect_only=args.get("connect_only") is True,
            )
        else:
            data, truncated, timed_out = await _udp(ip, port, payload, max_bytes, timeout_s)
        if dns_id is not None and data:
            try:
                dns_result = dns_wire.parse_response(data, dns_id)
                if dns_result["truncated"]:  # large response: redo over TCP
                    data = await _dns_tcp(ip, port, payload, timeout_s)
                    dns_result = dns_wire.parse_response(data, dns_id)
                    dns_result["via"] = "tcp"
            except dns_wire.DnsError as exc:
                audit("failed", ip, len(payload), len(data))
                return _err(502, "dns_invalid_response", str(exc))
    except (OSError, asyncio.TimeoutError, ssl.SSLError) as exc:
        audit("failed", ip, len(payload))
        reason = str(exc) or type(exc).__name__
        hint = (
            " — outbound port 25 is often blocked by providers/VPS; run the gateway "
            "on a network with port 25 open" if port == 25 and isinstance(exc, asyncio.TimeoutError) else ""
        )
        return _err(502, "connect_failed", f"failed to connect to {host}:{port}: {reason}{hint}")
    finally:
        _inflight[user_id] -= 1
        if _inflight[user_id] <= 0:
            _inflight.pop(user_id, None)

    sent_total = len(payload) + (
        sum(len(st["send"]) for st in dialog_steps) if dialog_steps else 0
    )
    audit("timeout" if timed_out and not data else "ok", ip, sent_total, len(data))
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
                **({"dns": dns_result} if dns_result is not None else {}),
                **({"dialog": dialog_result} if dialog_result is not None else {}),
            },
        },
        status_code=200,
    )
