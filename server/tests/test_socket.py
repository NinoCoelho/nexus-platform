# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tool `socket` on the server: group policy, anti-SSRF and dispatch."""

from __future__ import annotations

import asyncio
import json

import pytest

from nexus_platform_server.socket_dispatch import server_socket
from nexus_platform_server.socket_policy import SocketPolicy, allowed_entry, ip_permitted, socket_policy


def _plan(flags):
    return {"flags_json": json.dumps(flags)}


@pytest.mark.parametrize("flags", [None, {}, {"can_server_socket": False}, {"can_server_socket": "yes"}])
def test_policy_denied_by_default(flags):
    assert socket_policy(_plan(flags) if flags is not None else None) is None


def test_policy_clamps_and_parses():
    p = socket_policy(_plan({"can_server_socket": True, "socket_allow": ["MX.Example.com:25", " ", 3],
                             "socket_timeout_s": 9999, "socket_max_bytes": 0}))
    assert p.allow == ("mx.example.com:25",) and p.timeout_s == 120 and p.max_bytes == 1


def test_allowlist_matching():
    p = SocketPolicy(allow=("a.com:25", "*.corp.io:*", "10.0.0.5:7000"))
    assert allowed_entry(p, "a.com", 25) and not allowed_entry(p, "a.com", 26)
    assert allowed_entry(p, "x.corp.io", 1234) and not allowed_entry(p, "corp.io", 1)
    assert not allowed_entry(p, "evil-a.com", 25)
    assert not allowed_entry(SocketPolicy(), "a.com", 25)  # empty denies everything


@pytest.mark.parametrize("entry", ["*", "*:*"])
def test_allow_all_matches_any_destination(entry):
    p = SocketPolicy(allow=(entry,))
    assert allowed_entry(p, "a.dns.br", 53) and allowed_entry(p, "x.org", 25)
    assert ip_permitted("8.8.8.8", entry)
    assert not ip_permitted("127.0.0.1", entry)  # allow-all does not open the internal network
    assert not ip_permitted("169.254.169.254", entry)


def test_private_ip_only_when_listed_literally():
    assert ip_permitted("8.8.8.8", "a.com:53")
    assert not ip_permitted("127.0.0.1", "a.com:25")  # hostname → loopback (rebinding)
    assert not ip_permitted("169.254.169.254", "*.x.com:80")
    assert ip_permitted("127.0.0.1", "127.0.0.1:9000")


class Store:
    def __init__(self):
        self.rows = []

    def insert_socket_audit(self, **kw):
        self.rows.append(kw)


async def _call(policy, args, store=None, resolver=None):
    store = store or Store()
    r = await server_socket(store=store, user={"id": "u1"}, policy=policy, args=args, resolver=resolver)
    return r.status_code, json.loads(r.body), store


async def _echo_server():
    async def handle(reader, writer):
        data = await reader.readline()
        writer.write(b"echo:" + data)
        await writer.drain()
        writer.close()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1]


async def test_tcp_roundtrip_and_audit():
    srv, port = await _echo_server()
    async with srv:
        pol = SocketPolicy(allow=(f"127.0.0.1:{port}",))
        code, body, store = await _call(pol, {"host": "127.0.0.1", "port": port, "send": "hi\n", "until": "\n"})
    assert code == 200 and body["result"]["data"] == "echo:hi\n"
    assert store.rows[0]["status"] == "ok" and store.rows[0]["bytes_in"] == 8


async def test_not_in_allowlist_denied_and_audited():
    code, body, store = await _call(SocketPolicy(allow=("a.com:25",)), {"host": "b.com", "port": 25})
    assert code == 403 and body["error"]["code"] == "destination_not_allowed"
    assert store.rows[0]["status"] == "denied"


async def test_rebinding_hostname_to_loopback_blocked():
    async def resolver(host, port):
        return ["127.0.0.1"]

    code, body, _ = await _call(SocketPolicy(allow=("evil.com:25",)), {"host": "evil.com", "port": 25},
                                resolver=resolver)
    assert code == 403 and body["error"]["code"] == "destination_blocked"


async def test_truncates_to_max_bytes():
    async def handle(reader, writer):
        writer.write(b"x" * 5000)
        await writer.drain()
        writer.close()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    async with srv:
        code, body, _ = await _call(SocketPolicy(allow=(f"127.0.0.1:{port}",), max_bytes=100),
                                    {"host": "127.0.0.1", "port": port})
    assert code == 200 and body["result"]["bytes_received"] == 100 and body["result"]["truncated"]


async def test_connection_refused_is_clean_error():
    srv, port = await _echo_server()
    srv.close()
    await srv.wait_closed()
    code, body, store = await _call(SocketPolicy(allow=(f"127.0.0.1:{port}",)), {"host": "127.0.0.1", "port": port})
    assert code == 502 and body["error"]["code"] == "connect_failed" and store.rows[0]["status"] == "failed"


async def test_udp_roundtrip():
    loop = asyncio.get_running_loop()

    class Echo(asyncio.DatagramProtocol):
        def connection_made(self, t):
            self.t = t

        def datagram_received(self, data, addr):
            self.t.sendto(b"pong:" + data, addr)

    transport, _ = await loop.create_datagram_endpoint(Echo, local_addr=("127.0.0.1", 0))
    port = transport.get_extra_info("sockname")[1]
    try:
        code, body, _ = await _call(SocketPolicy(allow=(f"127.0.0.1:{port}",)),
                                    {"host": "127.0.0.1", "port": port, "protocol": "udp", "send": "ping"})
    finally:
        transport.close()
    assert code == 200 and body["result"]["data"] == "pong:ping"


# --- roteamento no bridge (gateway) ---------------------------------------
from pathlib import Path  # noqa: E402

from test_terminal_sandbox import _dispatch, _serve, _user  # noqa: E402


@pytest.mark.parametrize("flags,code", [
    ({}, "socket_not_enabled"),
    ({"can_server_socket": True, "socket_allow": ["a.com:25"]}, "destination_not_allowed"),
])
async def test_bridge_socket_gate(tmp_path: Path, flags, code):
    app, server, port = await _serve(tmp_path)
    try:
        _user(app, flags)
        r = await _dispatch(port, {"tool": "socket", "args": {"host": "b.com", "port": 25}})
        assert r.status_code == 403 and r.json()["error"]["code"] == code
    finally:
        server.should_exit = True
        await asyncio.sleep(0.1)


async def test_send_base64_tolerates_whitespace_and_missing_padding():
    got = []

    async def handle(reader, writer):
        got.append(await reader.read(3))
        writer.close()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    async with srv:
        # "abc" = YWJj ; with space in the middle; "ab" = YWI= without padding
        code, _, _ = await _call(SocketPolicy(allow=(f"127.0.0.1:{port}",)),
                                 {"host": "127.0.0.1", "port": port, "send_base64": "YW Jj"})
        code2, body2, _ = await _call(SocketPolicy(allow=("a.com:1",)),
                                      {"host": "a.com", "port": 1, "send_base64": "***"})
    assert code == 200 and got == [b"abc"]
    assert code2 == 400


# --- modo DNS e connect_only ---------------------------------------------
import struct  # noqa: E402

from nexus_platform_server import dns_wire  # noqa: E402


def _mx_reply(query: bytes, *, tc: bool = False) -> bytes:
    qid = query[:2]
    qend = 12 + query[12:].index(b"\x00") + 1 + 4
    question = query[12:qend]
    flags = 0x8180 | (0x0200 if tc else 0)
    if tc:
        return qid + struct.pack(">HHHHH", flags, 1, 0, 0, 0) + question
    exch = b"\x04mail\xc0\x0c"  # "mail" + pointer to the question name
    rr = b"\xc0\x0c" + struct.pack(">HHIH", 15, 1, 300, 2 + len(exch)) + struct.pack(">H", 10) + exch
    return qid + struct.pack(">HHHHH", flags, 1, 1, 0, 0) + question + rr


def test_dns_build_and_parse_roundtrip():
    pkt, qid = dns_wire.build_query("adimax.com.br", "MX")
    assert len(pkt) == 31 and pkt[12:] == b"\x06adimax\x03com\x02br\x00\x00\x0f\x00\x01"
    res = dns_wire.parse_response(_mx_reply(pkt), qid)
    assert res["rcode"] == "NOERROR"
    assert res["answers"][0]["data"] == {"preference": 10, "exchange": "mail.adimax.com.br"}
    with pytest.raises(dns_wire.DnsError):
        dns_wire.parse_response(_mx_reply(pkt), qid ^ 1)  # id errado
    with pytest.raises(dns_wire.DnsError):
        dns_wire.build_query("a..b", "MX")
    with pytest.raises(dns_wire.DnsError):
        dns_wire.build_query("a.com", "BOGUS")


async def test_dns_mode_over_udp_and_tcp_fallback_on_truncation():
    loop = asyncio.get_running_loop()
    state = {"udp": 0}

    class Dns(asyncio.DatagramProtocol):
        def connection_made(self, t):
            self.t = t

        def datagram_received(self, data, addr):
            state["udp"] += 1
            self.t.sendto(_mx_reply(data, tc=True), addr)  # forces TC → TCP

    transport, _ = await loop.create_datagram_endpoint(Dns, local_addr=("127.0.0.1", 0))
    port = transport.get_extra_info("sockname")[1]

    async def tcp_handle(reader, writer):
        n = struct.unpack(">H", await reader.readexactly(2))[0]
        reply = _mx_reply(await reader.readexactly(n))
        writer.write(struct.pack(">H", len(reply)) + reply)
        await writer.drain()
        writer.close()

    srv = await asyncio.start_server(tcp_handle, "127.0.0.1", port)
    try:
        code, body, store = await _call(
            SocketPolicy(allow=(f"127.0.0.1:{port}",)),
            {"host": "127.0.0.1", "port": port, "dns": {"name": "adimax.com.br", "type": "mx"}},
        )
    finally:
        transport.close()
        srv.close()
    assert code == 200, body
    dns = body["result"]["dns"]
    assert dns["via"] == "tcp" and dns["answers"][0]["data"]["exchange"] == "mail.adimax.com.br"
    assert state["udp"] == 1


async def test_dns_mode_respects_allowlist():
    code, body, _ = await _call(SocketPolicy(allow=("1.1.1.1:53",)), {"dns": {"name": "a.com"}})
    assert code == 403 and body["error"]["code"] == "destination_not_allowed"  # 8.8.8.8 not allowed


async def test_dns_invalid_args():
    code, _, _ = await _call(SocketPolicy(allow=("*",)), {"dns": {"name": "a.com", "type": "XX"}})
    assert code == 400


async def test_connect_only_returns_fast_without_reading():
    async def silent(reader, writer):  # accepts and never replies; closes when the client leaves
        await reader.read()
        writer.close()

    srv = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    async with srv:
        code, body, _ = await _call(SocketPolicy(allow=(f"127.0.0.1:{port}",)),
                                    {"host": "127.0.0.1", "port": port, "connect_only": True, "timeout_s": 5})
    assert code == 200 and body["result"]["connected"] and body["result"]["duration_ms"] < 1000
    assert body["result"]["bytes_received"] == 0 and not body["result"]["timed_out"]


# --- ping ICMP --------------------------------------------------------------
from nexus_platform_server import icmp_ping  # noqa: E402
from nexus_platform_server.socket_policy import allowed_host_entry  # noqa: E402


def test_icmp_checksum_and_reply_parsing():
    pkt = icmp_ping.build_echo(0x1234, 7, b"abcd")
    assert icmp_ping._checksum(pkt) == 0  # a valid checksum sums to zero
    reply = b"\x00\x00\x00\x00\x12\x34\x00\x07abcd"
    assert icmp_ping.parse_reply(reply) == (7, 0)
    assert icmp_ping.parse_reply(b"\x45" + b"\x00" * 19 + reply) == (7, 0)  # with IP header (macOS)
    assert icmp_ping.parse_reply(b"\x08\x00\x00\x00\x12\x34\x00\x07") is None  # it's a request


def test_ping_allowlist_ignores_port():
    p = SocketPolicy(allow=("a.com:25", "*.corp.io:443"))
    assert allowed_host_entry(p, "a.com") and allowed_host_entry(p, "x.corp.io")
    assert not allowed_host_entry(p, "b.com") and not allowed_host_entry(SocketPolicy(), "a.com")


async def test_ping_flow_with_fake_icmp_and_audit():
    seen = {}

    async def fake_ping(ip, *, count, per_reply_timeout, deadline):
        seen.update(ip=ip, count=count)
        return {"ip": ip, "sent": count, "received": count, "loss_pct": 0.0,
                "min_ms": 1.0, "avg_ms": 1.5, "max_ms": 2.0, "replies": []}

    async def resolver(host, port):
        return ["2001:db8::1", "93.184.216.34"]  # v6 ignored, public v4 used

    store = Store()
    r = await server_socket(store=store, user={"id": "u1"}, policy=SocketPolicy(allow=("example.com:80",)),
                            args={"host": "example.com", "ping": {"count": 99}}, resolver=resolver, ping_fn=fake_ping)
    body = json.loads(r.body)
    assert r.status_code == 200 and body["result"]["ping"]["received"] == 10  # count limitado a 10
    assert seen["ip"] == "93.184.216.34"
    assert store.rows[0]["protocol"] == "icmp" and store.rows[0]["status"] == "ok"


async def test_ping_denied_and_private_blocked():
    code, body, _ = await _call(SocketPolicy(allow=("a.com:1",)), {"host": "b.com", "ping": {}})
    assert code == 403 and body["error"]["code"] == "destination_not_allowed"

    async def rebind(host, port):
        return ["10.0.0.5"]

    code, body, _ = await _call(SocketPolicy(allow=("*",)), {"host": "evil.com", "ping": {}}, resolver=rebind)
    assert code == 403 and body["error"]["code"] == "destination_blocked"


async def test_ping_reports_icmp_unavailable():
    async def nope(ip, **kw):
        raise icmp_ping.IcmpUnavailable("no permission")

    r = await server_socket(store=Store(), user={"id": "u1"}, policy=SocketPolicy(allow=("*",)),
                            args={"host": "8.8.8.8", "ping": {}}, ping_fn=nope)
    assert r.status_code == 501 and json.loads(r.body)["error"]["code"] == "icmp_unavailable"


async def test_real_icmp_to_loopback_when_permitted():
    try:
        res = await icmp_ping.ping("127.0.0.1", count=2, per_reply_timeout=1.0,
                                   deadline=__import__("time").monotonic() + 5)
    except icmp_ping.IcmpUnavailable:
        pytest.skip("unprivileged ICMP unavailable on this host")
    assert res["sent"] == 2 and res["received"] == 2 and res["loss_pct"] == 0.0


# --- multi-step dialogue (SMTP) ---------------------------------------------
from nexus_platform_server.socket_dispatch import _parse_steps  # noqa: E402


async def _smtp_server():
    log: list[str] = []

    async def handle(reader, writer):
        writer.write(b"220 mx.test ESMTP\r\n")
        await writer.drain()
        while True:
            line = (await reader.readline()).decode().strip()
            if not line:
                break
            log.append(line)
            cmd = line.split()[0].upper()
            if cmd == "EHLO":
                writer.write(b"250-mx.test\r\n250-PIPELINING\r\n250 SIZE 100\r\n")
            elif cmd == "MAIL":
                writer.write(b"250 2.1.0 OK\r\n")
            elif cmd == "RCPT":
                ok = "exists@" in line
                writer.write(b"250 2.1.5 OK\r\n" if ok else b"550 5.1.1 no such user\r\n")
            elif cmd == "QUIT":
                writer.write(b"221 bye\r\n")
                await writer.drain()
                break
            await writer.drain()
        writer.close()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1], log


_FINAL = r"^\d{3} "


async def test_dialog_smtp_ehlo_mail_rcpt_single_connection():
    srv, port, log = await _smtp_server()
    async with srv:
        steps = [
            {"until_regex": _FINAL},  # banner
            {"send": "EHLO test.local\r\n", "until_regex": _FINAL},  # multilinha 250-/250
            {"send": "MAIL FROM:<a@test.local>\r\n", "until_regex": _FINAL},
            {"send": "RCPT TO:<exists@mx.test>\r\n", "until_regex": _FINAL},
            {"send": "RCPT TO:<ghost@mx.test>\r\n", "until_regex": _FINAL},
            {"send": "QUIT\r\n", "until_regex": _FINAL},
        ]
        code, body, store = await _call(SocketPolicy(allow=(f"127.0.0.1:{port}",)),
                                        {"host": "127.0.0.1", "port": port, "dialog": {"steps": steps}})
    assert code == 200, body
    got = [s["received"] for s in body["result"]["dialog"]["steps"]]
    assert got[0].startswith("220") and "250 SIZE 100" in got[1] and got[1].count("\r\n") == 3
    assert got[3].startswith("250") and got[4].startswith("550")
    assert [l.split()[0] for l in log] == ["EHLO", "MAIL", "RCPT", "RCPT", "QUIT"]  # ONE connection
    assert store.rows[0]["status"] == "ok" and store.rows[0]["bytes_out"] > 50


async def test_dialog_idle_without_marker_and_peer_close():
    async def handle(reader, writer):
        writer.write(b"hello\r\n")
        await writer.drain()
        await reader.readline()
        writer.close()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    async with srv:
        steps = [{"idle_ms": 100}, {"send": "x\r\n"}]
        code, body, _ = await _call(SocketPolicy(allow=(f"127.0.0.1:{port}",)),
                                    {"host": "127.0.0.1", "port": port, "dialog": {"steps": steps}, "timeout_s": 5})
    d = body["result"]["dialog"]
    assert code == 200 and d["steps"][0]["received"] == "hello\r\n" and d["closed_by_peer"]


def test_dialog_blocks_smtp_data_and_validates():
    assert _parse_steps([{"send": "EHLO x\r\n"}, {"send": "DATA\r\n"}], 25) == "smtp_data_blocked"
    assert _parse_steps([{"send": "MAIL FROM:<a@b>\r\nbdat 10\r\n"}], 587) == "smtp_data_blocked"
    assert isinstance(_parse_steps([{"send": "DATA\r\n"}], 9999), list)  # SMTP ports only
    assert isinstance(_parse_steps([], 25), str)
    assert isinstance(_parse_steps([{}] * 21, 25), str)
    assert isinstance(_parse_steps([{"until_regex": "("}], 25), str)  # invalid regex → 400


async def test_dialog_requires_tcp_and_allowlist():
    code, _, _ = await _call(SocketPolicy(allow=("*",)),
                             {"host": "8.8.8.8", "port": 53, "protocol": "udp", "dialog": {"steps": [{}]}})
    assert code == 400
    code, body, _ = await _call(SocketPolicy(allow=("a.com:25",)),
                                {"host": "b.com", "port": 25, "dialog": {"steps": [{}]}})
    assert code == 403 and body["error"]["code"] == "destination_not_allowed"
