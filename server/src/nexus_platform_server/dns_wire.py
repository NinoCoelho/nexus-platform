# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Building and reading DNS messages (RFC 1035) for the ``socket`` tool.

Keeps the agent from hand-assembling packets (base64 of bytes is brittle for an LLM).
Only what is needed: one question, answer with A/AAAA/MX/TXT/NS/CNAME/PTR/SOA.
"""

from __future__ import annotations

import base64
import ipaddress
import secrets
import struct
from typing import Any

QTYPES = {
    "A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "PTR": 12, "MX": 15,
    "TXT": 16, "AAAA": 28, "SRV": 33, "ANY": 255,
}
_QTYPE_NAMES = {v: k for k, v in QTYPES.items()}
RCODES = {0: "NOERROR", 1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 4: "NOTIMP", 5: "REFUSED"}


class DnsError(ValueError):
    pass


def build_query(name: str, qtype: str = "MX") -> tuple[bytes, int]:
    """→ (pacote, id). RD ligado (resolvedor recursivo)."""
    code = QTYPES.get(qtype.upper())
    if code is None:
        raise DnsError(f"unsupported DNS type: {qtype!r} (use {', '.join(sorted(QTYPES))})")
    host = name.strip().rstrip(".")
    if not host or len(host) > 253:
        raise DnsError("DNS name empty or too long")
    qname = b""
    for label in host.split("."):
        try:
            raw = label.encode("idna") if not label.isascii() else label.encode("ascii")
        except UnicodeError as exc:
            raise DnsError(f"invalid label: {label!r}") from exc
        if not raw or len(raw) > 63:
            raise DnsError(f"invalid label: {label!r}")
        qname += bytes([len(raw)]) + raw
    msg_id = secrets.randbits(16)
    header = struct.pack(">HHHHHH", msg_id, 0x0100, 1, 0, 0, 0)
    return header + qname + b"\x00" + struct.pack(">HH", code, 1), msg_id


def _read_name(data: bytes, pos: int) -> tuple[str, int]:
    labels: list[str] = []
    end = -1
    jumps = 0
    while True:
        if pos >= len(data):
            raise DnsError("truncated response")
        length = data[pos]
        if length & 0xC0 == 0xC0:  # compression pointer
            if pos + 1 >= len(data):
                raise DnsError("ponteiro truncado")
            if end < 0:
                end = pos + 2
            pos = ((length & 0x3F) << 8) | data[pos + 1]
            jumps += 1
            if jumps > 32:
                raise DnsError("compression loop")
            continue
        pos += 1
        if length == 0:
            break
        if pos + length > len(data):
            raise DnsError("label truncado")
        labels.append(data[pos:pos + length].decode("ascii", "replace"))
        pos += length
    return ".".join(labels), (end if end >= 0 else pos)


def _rdata(rtype: int, data: bytes, start: int, rdlen: int) -> Any:
    end = start + rdlen
    if end > len(data):
        raise DnsError("rdata truncado")
    if rtype == 1 and rdlen == 4:
        return str(ipaddress.IPv4Address(data[start:end]))
    if rtype == 28 and rdlen == 16:
        return str(ipaddress.IPv6Address(data[start:end]))
    if rtype == 15 and rdlen >= 3:
        pref = struct.unpack(">H", data[start:start + 2])[0]
        exch, _ = _read_name(data, start + 2)
        return {"preference": pref, "exchange": exch}
    if rtype in (2, 5, 12):
        return _read_name(data, start)[0]
    if rtype == 16:
        parts, pos = [], start
        while pos < end:
            ln = data[pos]
            parts.append(data[pos + 1:pos + 1 + ln].decode("utf-8", "replace"))
            pos += 1 + ln
        return "".join(parts)
    if rtype == 6:
        mname, pos = _read_name(data, start)
        rname, pos = _read_name(data, pos)
        serial, refresh, retry, expire, minimum = struct.unpack(">IIIII", data[pos:pos + 20])
        return {"mname": mname, "rname": rname, "serial": serial, "refresh": refresh,
                "retry": retry, "expire": expire, "minimum": minimum}
    return base64.b64encode(data[start:end]).decode("ascii")


def parse_response(data: bytes, expect_id: int | None = None) -> dict[str, Any]:
    if len(data) < 12:
        raise DnsError("resposta DNS curta demais")
    msg_id, flags, qd, an, ns, ar = struct.unpack(">HHHHHH", data[:12])
    if expect_id is not None and msg_id != expect_id:
        raise DnsError("response id does not match the query")
    pos = 12
    for _ in range(qd):
        _, pos = _read_name(data, pos)
        pos += 4
    records: dict[str, list[dict[str, Any]]] = {"answers": [], "authority": [], "additional": []}
    for section, count in (("answers", an), ("authority", ns), ("additional", ar)):
        for _ in range(count):
            name, pos = _read_name(data, pos)
            if pos + 10 > len(data):
                raise DnsError("registro truncado")
            rtype, _cls, ttl, rdlen = struct.unpack(">HHIH", data[pos:pos + 10])
            pos += 10
            records[section].append({
                "name": name, "type": _QTYPE_NAMES.get(rtype, str(rtype)), "ttl": ttl,
                "data": _rdata(rtype, data, pos, rdlen),
            })
            pos += rdlen
    rcode = flags & 0xF
    return {
        "id": msg_id, "rcode": RCODES.get(rcode, str(rcode)),
        "truncated": bool(flags & 0x0200), "authoritative": bool(flags & 0x0400),
        **records,
    }
