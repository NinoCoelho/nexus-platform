"""Tool `socket` no servidor: política do grupo, anti-SSRF e despacho."""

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
    assert not allowed_entry(SocketPolicy(), "a.com", 25)  # vazia nega tudo


@pytest.mark.parametrize("entry", ["*", "*:*"])
def test_allow_all_matches_any_destination(entry):
    p = SocketPolicy(allow=(entry,))
    assert allowed_entry(p, "a.dns.br", 53) and allowed_entry(p, "x.org", 25)
    assert ip_permitted("8.8.8.8", entry)
    assert not ip_permitted("127.0.0.1", entry)  # allow-all não abre rede interna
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
