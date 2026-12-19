# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Política da tool ``socket`` no servidor (docs/server-socket.md).

Permissão por GRUPO (flags do plano): ``can_server_socket`` (default falso) +
``socket_allow`` (allowlist de destinos). Sem entrada na allowlist, nada abre.

Entradas da allowlist: ``host:porta``, ``host:*``, ``*.dominio:porta``,
``1.2.3.4:porta``. A porta é obrigatória (``*`` = qualquer). ``*`` (ou
``*:*``) libera qualquer destino PÚBLICO — o bloqueio de IPs não públicos
continua valendo.

Anti-SSRF: o host é resolvido AQUI e a conexão vai para o IP já validado
(sem segunda resolução → sem DNS rebinding). IPs não-globais (loopback,
RFC1918, link-local, metadata) só são aceitos quando o admin os lista
**literalmente** como IP na allowlist.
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
    """``None`` quando o plano NÃO libera o socket no servidor (default)."""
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
    if entry == "*":  # atalho: qualquer host, qualquer porta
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
    """Primeira entrada da allowlist que cobre host:porta (ou None)."""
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
    """ICMP não tem porta: vale qualquer entrada cujo HOST case, seja qual for a porta."""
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
    """IP resolvido é aceitável? Globais sempre; privados só com IP literal na entry."""
    addr = ipaddress.ip_address(ip)
    if addr.is_global:
        return True
    parts = _split(entry)
    return bool(parts and is_literal_ip(parts[0]) and ipaddress.ip_address(parts[0].strip("[]")) == addr)
