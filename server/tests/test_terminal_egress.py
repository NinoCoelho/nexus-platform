# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Terminal — step 3: network filtered by an egress proxy with a domain allowlist.

* the proxy (CONNECT and plain HTTP) in-process, against local servers;
* the policy (`terminal_egress_allow`) and the container/sidecar assembly.
The test with real Docker is in test_terminal_sandbox_integration.py.
"""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path

import pytest

from nexus_platform_server.egress_proxy import (
    EgressProxy,
    Rules,
    host_allowed,
    is_public,
    parse_pattern,
)
from nexus_platform_server.terminal_sandbox import (
    EGRESS_NAME,
    EGRESS_NET,
    SandboxUnavailable,
    TerminalPolicy,
    TerminalSandbox,
    _container_uid_gid,
    terminal_policy,
)

from test_terminal_sandbox import FakeDocker

TOKEN = "tok123"


# --- domain list -------------------------------------------------------------
@pytest.mark.parametrize(
    "host,port,patterns,ok",
    [
        ("pypi.org", 443, ["pypi.org"], True),
        ("pypi.org", 80, ["pypi.org"], True),
        ("pypi.org", 8080, ["pypi.org"], False),  # no port ⇒ only 80/443
        ("pypi.org", 8080, ["pypi.org:8080"], True),
        ("pypi.org", 1, ["pypi.org:*"], True),
        ("files.pythonhosted.org", 443, ["*.pythonhosted.org"], True),
        ("pythonhosted.org", 443, ["*.pythonhosted.org"], False),  # wildcard does not match the apex
        ("evilpypi.org", 443, ["pypi.org"], False),
        ("x.pypi.org", 443, ["pypi.org"], False),  # exact does not include a subdomain
        ("PyPI.org.", 443, ["pypi.org"], True),  # case and trailing dot
        ("a.com", 443, [], False),
        ("a.com", 443, ["", "  ", "a b", "a/b"], False),  # invalid entries are ignored
    ],
)
def test_host_allowed(host, port, patterns, ok):
    assert host_allowed(host, port, patterns) is ok


def test_parse_pattern_rejects_garbage():
    assert parse_pattern("") is None and parse_pattern("a b") is None and parse_pattern("http://x") is None
    assert parse_pattern("*.x.com:443") == ("x.com", True, {443})


@pytest.mark.parametrize("ip,pub", [("93.184.216.34", True), ("127.0.0.1", False), ("10.0.0.5", False),
                                    ("172.17.0.1", False), ("192.168.1.1", False),
                                    ("169.254.169.254", False), ("100.64.0.1", False), ("::1", False),
                                    ("fd00::1", False), ("junk", False)])
def test_is_public(ip, pub):
    assert is_public(ip) is pub


def test_policy_egress_allow_is_validated():
    def pol(allow):
        return terminal_policy({"flags_json": json.dumps({"can_server_terminal": True, "terminal_egress_allow": allow})})

    assert pol(["PyPI.org", " *.npmjs.org ", "a b", "x/y", 5, ""]).egress_allow == ("pypi.org", "*.npmjs.org")
    assert pol("pypi.org").egress_allow == () and pol(None).egress_allow == ()
    assert len(pol([f"h{i}.com" for i in range(80)]).egress_allow) == 50


# --- in-process proxy ----------------------------------------------------------------
async def _upstream_echo():
    async def handle(r, w):
        data = await r.read(100)
        w.write(b"echo:" + data)
        await w.drain()
        w.close()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1]


async def _upstream_http():
    async def handle(r, w):
        head = await r.readuntil(b"\r\n\r\n")
        body = json.dumps({"first": head.split(b"\r\n")[0].decode(),
                           "proxy_auth_leaked": b"proxy-authorization" in head.lower()}).encode()
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)
        await w.drain()
        w.close()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1]


async def _proxy(tmp_path: Path, allow: list[str], *, allow_private=True):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"tokens": {TOKEN: {"user": "u1", "allow": allow}}}))
    proxy = EgressProxy(Rules(rules), allow_private=allow_private)
    srv = await asyncio.start_server(proxy.handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1], proxy


def _auth(token=TOKEN) -> str:
    return "Proxy-Authorization: Basic " + base64.b64encode(f"u1:{token}".encode()).decode() + "\r\n"


async def _talk(port: int, raw: bytes, read=4096) -> bytes:
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(raw)
    await w.drain()
    data = b""
    try:
        data = await asyncio.wait_for(r.read(read), timeout=5)
    finally:
        w.close()
    return data


async def test_connect_allowed_tunnels_data(tmp_path: Path):
    up, up_port = await _upstream_echo()
    srv, port, _ = await _proxy(tmp_path, [f"localhost:{up_port}"])
    try:
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"CONNECT localhost:{up_port} HTTP/1.1\r\nHost: x\r\n{_auth()}\r\n".encode())
        await w.drain()
        assert (await r.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 200")
        w.write(b"hello")
        await w.drain()
        assert await asyncio.wait_for(r.read(100), 5) == b"echo:hello"
        w.close()
    finally:
        srv.close(), up.close()


@pytest.mark.parametrize(
    "request_,status",
    [
        ("CONNECT localhost:{p} HTTP/1.1\r\nHost: x\r\n\r\n", b"407"),  # no credential
        ("CONNECT localhost:{p} HTTP/1.1\r\nHost: x\r\n" + _auth("wrong") + "\r\n", b"407"),  # wrong token
        ("CONNECT other.com:443 HTTP/1.1\r\nHost: x\r\n" + _auth() + "\r\n", b"403"),  # outside the list
        ("CONNECT localhost:9 HTTP/1.1\r\nHost: x\r\n" + _auth() + "\r\n", b"403"),  # port outside the list
        ("GET / HTTP/1.1\r\nHost: x\r\n" + _auth() + "\r\n", b"400"),  # not a proxy request
    ],
)
async def test_proxy_denials(tmp_path: Path, request_, status):
    up, up_port = await _upstream_echo()
    srv, port, _ = await _proxy(tmp_path, [f"localhost:{up_port}"])
    try:
        out = await _talk(port, request_.format(p=up_port).encode())
        assert out.split(b" ")[1] == status, out
    finally:
        srv.close(), up.close()


async def test_ssrf_blocked_even_when_listed(tmp_path: Path):
    """The admin listed 127.0.0.1/10.x/metadata by mistake or the DNS points inward:
    the proxy refuses any non-global IP (the sidecar is on the gateway's network)."""
    up, up_port = await _upstream_echo()
    srv, port, _ = await _proxy(tmp_path, [f"127.0.0.1:{up_port}", "localhost:*", "169.254.169.254:*"],
                                allow_private=False)
    try:
        for target in (f"127.0.0.1:{up_port}", f"localhost:{up_port}", "169.254.169.254:80"):
            out = await _talk(port, f"CONNECT {target} HTTP/1.1\r\nHost: x\r\n{_auth()}\r\n".encode())
            assert out.split(b" ")[1] == b"403" and b"anti-SSRF" in out, (target, out)
    finally:
        srv.close(), up.close()


async def test_plain_http_forward_rewrites_and_strips_credentials(tmp_path: Path):
    up, up_port = await _upstream_http()
    srv, port, _ = await _proxy(tmp_path, [f"localhost:{up_port}"])
    try:
        out = await _talk(port, f"GET http://localhost:{up_port}/a/b?x=1 HTTP/1.1\r\nHost: localhost\r\n{_auth()}\r\n".encode())
        assert out.startswith(b"HTTP/1.1 200")
        body = json.loads(out.split(b"\r\n\r\n", 1)[1])
        assert body["first"] == "GET /a/b?x=1 HTTP/1.1" and body["proxy_auth_leaked"] is False
        denied = await _talk(port, f"GET http://other.com/ HTTP/1.1\r\nHost: other.com\r\n{_auth()}\r\n".encode())
        assert denied.split(b" ")[1] == b"403"
    finally:
        srv.close(), up.close()


async def test_rules_reload_without_restart(tmp_path: Path):
    up, up_port = await _upstream_echo()
    srv, port, proxy = await _proxy(tmp_path, [])
    try:
        req = f"CONNECT localhost:{up_port} HTTP/1.1\r\nHost: x\r\n{_auth()}\r\n".encode()
        assert (await _talk(port, req)).split(b" ")[1] == b"403"
        rules = tmp_path / "rules.json"
        rules.write_text(json.dumps({"tokens": {TOKEN: {"user": "u1", "allow": [f"localhost:{up_port}"]}}}))
        import os, time
        os.utime(rules, (time.time() + 5, time.time() + 5))  # new mtime (FS granularity)
        assert (await _talk(port, req)).startswith(b"HTTP/1.1 200")
        rules.unlink()  # file vanishes ⇒ denies everything
        assert (await _talk(port, req)).split(b" ")[1] == b"407"
    finally:
        srv.close(), up.close()


# --- container and sidecar assembly --------------------------------------------------
FILTERED = TerminalPolicy(egress_allow=("pypi.org", "*.pythonhosted.org"))


def test_run_args_filtered_uses_internal_network_and_proxy_env(tmp_path: Path):
    sb = TerminalSandbox(docker=FakeDocker(), egress_dir=tmp_path / "eg")
    flat = sb.run_args("u1", tmp_path / "ws", FILTERED, egress_token="abc")
    text = " ".join(flat)
    assert f"--network {EGRESS_NET}" in text and "--network bridge" not in text and "--network none" not in text
    assert f"HTTPS_PROXY=http://u1:abc@{EGRESS_NAME}:3128" in text and "NO_PROXY=" in flat
    with pytest.raises(ValueError):
        sb.run_args("u1", tmp_path, FILTERED)  # without a token there is no way to authenticate
    # without a list, the two old modes stay the same
    assert "--network none" in " ".join(sb.run_args("u1", tmp_path, TerminalPolicy()))
    assert "--network bridge" in " ".join(sb.run_args("u1", tmp_path, TerminalPolicy(network=True)))
    # the domain list beats "full network": the most restrictive prevails
    both = TerminalPolicy(network=True, egress_allow=("a.com",))
    assert f"--network {EGRESS_NET}" in " ".join(sb.run_args("u1", tmp_path, both, "t"))


async def test_filtered_container_provisions_sidecar_and_rules(tmp_path: Path):
    fake = FakeDocker()
    eg = tmp_path / "eg"
    sb = TerminalSandbox(docker=fake, egress_dir=eg)

    async def _fake(*args, timeout=None):  # network doesn't exist yet; sidecar "responds" on the probe
        fake.calls.append(args)
        if args[:2] == ("network", "inspect"):
            return 1, b"", b""
        if args[0] == "exec" and EGRESS_NAME in args:
            return 0, b"", b""
        if args[0] == "inspect":  # the user's container comes into existence after `run`
            ran = any(c[0] == "run" and EGRESS_NAME not in c for c in fake.calls)
            return 0, (b"true" if ran else b"false"), b""
        return 0, b"", b""

    sb._docker = _fake
    await sb.exec(user_id="u1", op_id="o1", command="pip install x", cwd=None, timeout_s=5,
                  workspace=tmp_path / "ws", policy=FILTERED)
    names = [c[:2] for c in fake.calls]
    assert ("network", "create") in names and ("network", "connect") in names
    create = next(c for c in fake.calls if c[:2] == ("network", "create"))
    assert "--internal" in create
    sidecar = next(c for c in fake.calls if c[0] == "run" and EGRESS_NAME in c)
    flat = " ".join(sidecar)
    assert "--cap-drop ALL" in flat and "--read-only" in flat and "egress_proxy.py:/egress_proxy.py:ro" in flat
    assert f"{eg}:/egress:ro" in flat and f"--network {EGRESS_NET}" in flat
    rules = json.loads((eg / "rules.json").read_text())
    (token, entry), = rules["tokens"].items()
    assert entry == {"user": "u1", "allow": ["pypi.org", "*.pythonhosted.org"]}
    assert oct((eg / "rules.json").stat().st_mode & 0o777) == "0o600"
    user_run = next(c for c in fake.calls if c[0] == "run" and c is not sidecar)
    assert f"HTTPS_PROXY=http://u1:{token}@{EGRESS_NAME}:3128" in " ".join(user_run)

    # changing the list applies from the next command; removing the user revokes the token
    await sb.exec(user_id="u1", op_id="o2", command="x", cwd=None, timeout_s=5, workspace=tmp_path / "ws",
                  policy=TerminalPolicy(egress_allow=("npmjs.org",)))
    assert json.loads((eg / "rules.json").read_text())["tokens"][token]["allow"] == ["npmjs.org"]
    await sb.remove("u1")
    assert json.loads((eg / "rules.json").read_text())["tokens"] == {}


async def test_filtered_without_egress_dir_fails_closed(tmp_path: Path):
    sb = TerminalSandbox(docker=FakeDocker())  # without egress_dir
    with pytest.raises(SandboxUnavailable):
        await sb.exec(user_id="u1", op_id="o", command="x", cwd=None, timeout_s=5,
                      workspace=tmp_path, policy=FILTERED)


@pytest.mark.parametrize(
    "security, user",
    [(b"[name=seccomp,profile=builtin name=rootless]", "0:0"), (b"[name=seccomp]", None)],
)
async def test_proxy_user_can_read_rules_on_rootless(tmp_path, security, user):
    calls: list[tuple] = []

    async def docker(*args, timeout=None):
        calls.append(args)
        return 0, security if args[0] == "info" else b"", b""

    await TerminalSandbox(docker=docker, egress_dir=tmp_path)._ensure_egress_infra()
    run = next(a for a in calls if a[0] == "run")
    assert run[run.index("--user") + 1] == (user or _container_uid_gid())
