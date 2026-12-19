# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Unprivileged ICMP ping (``SOCK_DGRAM``/``IPPROTO_ICMP`` socket) — IPv4.

macOS allows it without root. On Linux it requires the gateway's GID in
``net.ipv4.ping_group_range`` (sysctl); without that it raises ``IcmpUnavailable``.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import struct
import time
from typing import Any


class IcmpUnavailable(RuntimeError):
    pass


def _checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack(f">{len(data) // 2}H", data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return ~total & 0xFFFF


def build_echo(ident: int, seq: int, payload: bytes) -> bytes:
    head = struct.pack(">BBHHH", 8, 0, 0, ident, seq)
    return struct.pack(">BBHHH", 8, 0, _checksum(head + payload), ident, seq) + payload


def parse_reply(data: bytes) -> tuple[int, int] | None:
    """→ (seq, type) of an Echo Reply; None if it isn't one."""
    if data and data[0] >> 4 == 4:  # macOS delivers the IP header along
        data = data[(data[0] & 0x0F) * 4:]
    if len(data) < 8:
        return None
    typ, _code, _ck, _ident, seq = struct.unpack(">BBHHH", data[:8])
    return (seq, typ) if typ == 0 else None


async def ping(ip: str, *, count: int, per_reply_timeout: float, deadline: float) -> dict[str, Any]:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
    except OSError as exc:
        raise IcmpUnavailable(
            "unprivileged ICMP is unavailable on this server "
            f"({exc}); on Linux set net.ipv4.ping_group_range to include the gateway GID"
        ) from exc
    sock.setblocking(False)
    loop = asyncio.get_running_loop()
    ident = os.getpid() & 0xFFFF
    payload = b"nexus-ping-" + bytes(range(32 - 11))
    replies: list[dict[str, Any]] = []
    try:
        sock.connect((ip, 0))  # datagram: doesn't block (and avoids asyncio's getaddrinfo)
        for seq in range(1, count + 1):
            if time.monotonic() >= deadline:
                break
            await loop.sock_sendall(sock, build_echo(ident, seq, payload))
            sent_at = time.monotonic()
            rtt: float | None = None
            while True:
                remaining = min(per_reply_timeout - (time.monotonic() - sent_at), deadline - time.monotonic())
                if remaining <= 0:
                    break
                try:
                    data = await asyncio.wait_for(loop.sock_recv(sock, 1024), remaining)
                except asyncio.TimeoutError:
                    break
                parsed = parse_reply(data)
                if parsed and parsed[0] == seq:
                    rtt = round((time.monotonic() - sent_at) * 1000, 2)
                    break
            replies.append({"seq": seq, "rtt_ms": rtt})
    except OSError as exc:
        raise IcmpUnavailable(f"ICMP send failed: {exc}") from exc
    finally:
        with contextlib.suppress(Exception):
            sock.close()
    got = [r["rtt_ms"] for r in replies if r["rtt_ms"] is not None]
    sent = len(replies)
    return {
        "ip": ip, "sent": sent, "received": len(got),
        "loss_pct": round(100 * (sent - len(got)) / sent, 1) if sent else 100.0,
        "min_ms": min(got) if got else None,
        "avg_ms": round(sum(got) / len(got), 2) if got else None,
        "max_ms": max(got) if got else None,
        "replies": replies,
    }
