# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Terminal — etapa 3: rede filtrada por proxy de saída com lista de domínios.

* o proxy (CONNECT e HTTP simples) em processo, contra servidores locais;
* a política (`terminal_egress_allow`) e a montagem do contêiner/sidecar.
O teste com Docker real está em test_terminal_sandbox_integration.py.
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
    terminal_policy,
)

from test_terminal_sandbox import FakeDocker

TOKEN = "tok123"


# --- lista de domínios --------------------------------------------------------------
@pytest.mark.parametrize(
    "host,port,patterns,ok",
    [
        ("pypi.org", 443, ["pypi.org"], True),
        ("pypi.org", 80, ["pypi.org"], True),
        ("pypi.org", 8080, ["pypi.org"], False),  # sem porta ⇒ só 80/443
        ("pypi.org", 8080, ["pypi.org:8080"], True),
        ("pypi.org", 1, ["pypi.org:*"], True),
        ("files.pythonhosted.org", 443, ["*.pythonhosted.org"], True),
        ("pythonhosted.org", 443, ["*.pythonhosted.org"], False),  # curinga não casa o apex
        ("evilpypi.org", 443, ["pypi.org"], False),
        ("x.pypi.org", 443, ["pypi.org"], False),  # exato não inclui subdomínio
        ("PyPI.org.", 443, ["pypi.org"], True),  # caixa e ponto final
        ("a.com", 443, [], False),
        ("a.com", 443, ["", "  ", "a b", "a/b"], False),  # entradas inválidas são ignoradas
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
                                    ("fd00::1", False), ("lixo", False)])
def test_is_public(ip, pub):
    assert is_public(ip) is pub


def test_policy_egress_allow_is_validated():
    def pol(allow):
        return terminal_policy({"flags_json": json.dumps({"can_server_terminal": True, "terminal_egress_allow": allow})})

    assert pol(["PyPI.org", " *.npmjs.org ", "a b", "x/y", 5, ""]).egress_allow == ("pypi.org", "*.npmjs.org")
    assert pol("pypi.org").egress_allow == () and pol(None).egress_allow == ()
    assert len(pol([f"h{i}.com" for i in range(80)]).egress_allow) == 50


# --- proxy em processo -----------------------------------------------------------------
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
        ("CONNECT localhost:{p} HTTP/1.1\r\nHost: x\r\n\r\n", b"407"),  # sem credencial
        ("CONNECT localhost:{p} HTTP/1.1\r\nHost: x\r\n" + _auth("errado") + "\r\n", b"407"),  # token errado
        ("CONNECT outro.com:443 HTTP/1.1\r\nHost: x\r\n" + _auth() + "\r\n", b"403"),  # fora da lista
        ("CONNECT localhost:9 HTTP/1.1\r\nHost: x\r\n" + _auth() + "\r\n", b"403"),  # porta fora da lista
        ("GET / HTTP/1.1\r\nHost: x\r\n" + _auth() + "\r\n", b"400"),  # não é pedido de proxy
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
    """O admin listou 127.0.0.1/10.x/metadata por engano ou o DNS aponta para dentro:
    o proxy recusa qualquer IP não-global (o sidecar está na rede do gateway)."""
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
        denied = await _talk(port, f"GET http://outro.com/ HTTP/1.1\r\nHost: outro.com\r\n{_auth()}\r\n".encode())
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
        os.utime(rules, (time.time() + 5, time.time() + 5))  # mtime novo (granularidade do FS)
        assert (await _talk(port, req)).startswith(b"HTTP/1.1 200")
        rules.unlink()  # arquivo some ⇒ nega tudo
        assert (await _talk(port, req)).split(b" ")[1] == b"407"
    finally:
        srv.close(), up.close()


# --- montagem do contêiner e do sidecar ---------------------------------------------------
FILTERED = TerminalPolicy(egress_allow=("pypi.org", "*.pythonhosted.org"))


def test_run_args_filtered_uses_internal_network_and_proxy_env(tmp_path: Path):
    sb = TerminalSandbox(docker=FakeDocker(), egress_dir=tmp_path / "eg")
    flat = sb.run_args("u1", tmp_path / "ws", FILTERED, egress_token="abc")
    text = " ".join(flat)
    assert f"--network {EGRESS_NET}" in text and "--network bridge" not in text and "--network none" not in text
    assert f"HTTPS_PROXY=http://u1:abc@{EGRESS_NAME}:3128" in text and "NO_PROXY=" in flat
    with pytest.raises(ValueError):
        sb.run_args("u1", tmp_path, FILTERED)  # sem token não há como autenticar
    # sem lista, os dois modos antigos continuam iguais
    assert "--network none" in " ".join(sb.run_args("u1", tmp_path, TerminalPolicy()))
    assert "--network bridge" in " ".join(sb.run_args("u1", tmp_path, TerminalPolicy(network=True)))
    # a lista de domínios vence "rede total": o mais restritivo prevalece
    both = TerminalPolicy(network=True, egress_allow=("a.com",))
    assert f"--network {EGRESS_NET}" in " ".join(sb.run_args("u1", tmp_path, both, "t"))


async def test_filtered_container_provisions_sidecar_and_rules(tmp_path: Path):
    fake = FakeDocker()
    eg = tmp_path / "eg"
    sb = TerminalSandbox(docker=fake, egress_dir=eg)

    async def _fake(*args, timeout=None):  # rede ainda não existe; sidecar "responde" no probe
        fake.calls.append(args)
        if args[:2] == ("network", "inspect"):
            return 1, b"", b""
        if args[0] == "exec" and EGRESS_NAME in args:
            return 0, b"", b""
        if args[0] == "inspect":  # o contêiner do usuário passa a existir depois do `run`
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

    # mudar a lista vale já no próximo comando; remover o usuário revoga o token
    await sb.exec(user_id="u1", op_id="o2", command="x", cwd=None, timeout_s=5, workspace=tmp_path / "ws",
                  policy=TerminalPolicy(egress_allow=("npmjs.org",)))
    assert json.loads((eg / "rules.json").read_text())["tokens"][token]["allow"] == ["npmjs.org"]
    await sb.remove("u1")
    assert json.loads((eg / "rules.json").read_text())["tokens"] == {}


async def test_filtered_without_egress_dir_fails_closed(tmp_path: Path):
    sb = TerminalSandbox(docker=FakeDocker())  # sem egress_dir
    with pytest.raises(SandboxUnavailable):
        await sb.exec(user_id="u1", op_id="o", command="x", cwd=None, timeout_s=5,
                      workspace=tmp_path, policy=FILTERED)
