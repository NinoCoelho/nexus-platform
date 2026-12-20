# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""http_call SSRF guard: private/internal destinations are refused (incl. redirects)."""

from __future__ import annotations

import http.server
import threading

import pytest

from platform_core.tools import http_call
from platform_core.tools.http_call import HttpCallHandler


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.0.0.5", "172.16.3.1", "192.168.1.1", "169.254.169.254",
    "100.64.0.1", "0.0.0.0", "224.0.0.1", "::1", "fc00::1", "fe80::1", "ff02::1",
    "::ffff:127.0.0.1", "::ffff:169.254.169.254", "::",
])
def test_private_ips_blocked(ip):
    import ipaddress
    assert http_call._ip_is_blocked(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"])
def test_public_ips_allowed(ip):
    import ipaddress
    assert not http_call._ip_is_blocked(ipaddress.ip_address(ip))


@pytest.fixture
def local_server():
    hits: list[str] = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"secret")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], hits
    srv.shutdown()


async def test_loopback_url_refused_before_request(local_server):
    port, hits = local_server
    h = HttpCallHandler()
    res = await h.invoke({"method": "GET", "url": f"http://127.0.0.1:{port}/x"})
    assert not res.ok and "private" in (res.error or "")
    res = await h.invoke({"method": "GET", "url": f"http://localhost:{port}/x"})
    assert not res.ok and "private" in (res.error or "")
    assert hits == []
    await h.aclose()


async def test_metadata_address_refused():
    h = HttpCallHandler()
    res = await h.invoke({"method": "GET", "url": "http://169.254.169.254/latest/meta-data/"})
    assert not res.ok and "private" in (res.error or "")
    await h.aclose()


async def test_download_refused_and_no_part_file(local_server, tmp_path, monkeypatch):
    from platform_core import vault

    port, hits = local_server
    monkeypatch.setattr(vault, "resolve_path", lambda p: tmp_path / p)
    h = HttpCallHandler()
    res = await h.invoke({"method": "GET", "url": f"http://127.0.0.1:{port}/x", "save_to": "o.bin"})
    assert not res.ok and hits == []
    assert list(tmp_path.iterdir()) == []
    await h.aclose()


async def test_redirect_hop_to_private_blocked(monkeypatch, tmp_path):
    """A 'public' host redirecting to a private address must be stopped at the hop."""
    from platform_core import vault

    hits: list[str] = []

    class Target(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"secret")

        def log_message(self, *a):
            pass

    target = http.server.HTTPServer(("127.0.0.1", 0), Target)
    tport = target.server_address[1]

    class Redirector(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{tport}/secret")
            self.end_headers()

        def log_message(self, *a):
            pass

    red = http.server.HTTPServer(("127.0.0.1", 0), Redirector)
    for s in (target, red):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    rport = red.server_address[1]

    # Pretend only the redirector's port is "public": block everything else.
    real_resolve = http_call._resolve_public

    def fake_resolve(host, port):
        if port == rport:
            return ["127.0.0.1"]
        return real_resolve(host, port)

    monkeypatch.setattr(http_call, "_resolve_public", fake_resolve)
    monkeypatch.setattr(http_call, "_check_url", lambda url: None)
    monkeypatch.setattr(vault, "resolve_path", lambda p: tmp_path / p)
    h = HttpCallHandler()
    # plain GET does not follow redirects (nothing leaks); download does and must be stopped
    res = await h.invoke({"method": "GET", "url": f"http://127.0.0.1:{rport}/"})
    assert res.status == 302
    res = await h.invoke({"method": "GET", "url": f"http://127.0.0.1:{rport}/", "save_to": "o.bin"})
    assert not res.ok and "private" in (res.error or ""), res
    assert hits == []
    assert not list(tmp_path.iterdir())
    await h.aclose()
    target.shutdown()
    red.shutdown()
