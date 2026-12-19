# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Policy of the ``socket`` tool on the server (docs/server-socket.md).

Permission per GROUP (plan flags): ``can_server_socket`` (default false) +
``socket_allow`` (destination allowlist). With no allowlist entry, nothing opens.

Allowlist entries: ``host:port``, ``host:*``, ``*.domain:port``,
``1.2.3.4:port``. The port is mandatory (``*`` = any). ``*`` (or
``*:*``) allows any PUBLIC destination — the blocking of non-public IPs
still applies.

Anti-SSRF: the host is resolved HERE and the connection goes to the already-validated IP
(no second resolution → no DNS rebinding). Non-global IPs (loopback,
RFC1918, link-local, metadata) are only accepted when the admin lists them
**literally** as an IP in the allowlist.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Any

from .capabilities import plan_flags


@dataclass(frozen=True)
class SocketPolicy:
    allow: tuple[str, ...] = field(default_factory=tuple)
    timeout_s: float = 15.0
    max_bytes: int = 64 * 1024
    max_concurrent: int = 4


def socket_policy(plan: dict[str, Any] | None) -> SocketPolicy | None:
    """``None`` when the plan does NOT allow the socket on the server (default)."""
    flags = plan_flags(plan)
    if flags.get("can_server_socket") is not True:
        return None

    def _num(key: str, default: float, lo: float, hi: float) -> float:
        try:
            value = float(flags.get(key, default))
        except (TypeError, ValueError):
            return default
        return min(max(value, lo), hi)

    raw = flags.get("socket_allow")
    allow = tuple(
        e.strip().lower() for e in raw if isinstance(e, str) and e.strip()
    ) if isinstance(raw, list) else ()
    return SocketPolicy(
        allow=allow,
        timeout_s=_num("socket_timeout_s", 15, 1, 120),
        max_bytes=int(_num("socket_max_bytes", 64 * 1024, 1, 1024 * 1024)),
        max_concurrent=int(_num("socket_max_concurrent", 4, 1, 16)),
    )


def _split(entry: str) -> tuple[str, str] | None:
    if entry == "*":  # shortcut: any host, any port
        return "*", "*"
    host, sep, port = entry.rpartition(":")
    if not sep or not host or not port:
        return None
    return host, port


def _host_matches(pattern: str, host: str) -> bool:
    if pattern == "*":
        return True
    if pattern.startswith("*."):
        return host.endswith(pattern[1:]) and len(host) > len(pattern) - 1
    return pattern == host


def allowed_entry(policy: SocketPolicy, host: str, port: int) -> str | None:
    """First allowlist entry that covers host:port (or None)."""
    host = host.strip().lower().rstrip(".")
    for entry in policy.allow:
        parts = _split(entry)
        if parts is None:
            continue
        pat_host, pat_port = parts
        if pat_port != "*" and pat_port != str(port):
            continue
        if _host_matches(pat_host.strip("[]"), host):
            return entry
    return None


def allowed_host_entry(policy: SocketPolicy, host: str) -> str | None:
    """ICMP has no port: any entry whose HOST matches applies, whatever the port."""
    host = host.strip().lower().rstrip(".")
    for entry in policy.allow:
        parts = _split(entry)
        if parts is not None and _host_matches(parts[0].strip("[]"), host):
            return entry
    return None


def is_literal_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip("[]"))
    except ValueError:
        return False
    return True


def ip_permitted(ip: str, entry: str) -> bool:
    """Is the resolved IP acceptable? Global ones always; private ones only with a literal IP in the entry."""
    addr = ipaddress.ip_address(ip)
    if addr.is_global:
        return True
    parts = _split(entry)
    return bool(parts and is_literal_ip(parts[0]) and ipaddress.ip_address(parts[0].strip("[]")) == addr)
