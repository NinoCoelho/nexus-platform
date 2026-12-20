# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""http_call insecure_tls: only with user confirmation, without credentials."""

from __future__ import annotations

import datetime
import http.server
import json
import ssl
import threading
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from platform_core.tools.http_call import HttpCallHandler


@pytest.fixture(autouse=True)
def _allow_loopback(monkeypatch):
    # these tests talk to a local TLS server; the SSRF guard is covered in test_http_call_ssrf
    from platform_core.tools import http_call

    monkeypatch.setattr(http_call, "_ip_is_blocked", lambda ip: False)


@pytest.fixture(autouse=True)
def _lang_pt(monkeypatch):
    # card labels follow the user language; these tests use pt-BR
    from platform_core import i18n

    monkeypatch.setattr(i18n, "_account_language", "pt-BR")


@pytest.fixture(scope="module")
def expired_https(tmp_path_factory):
    d = tmp_path_factory.mktemp("tls")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=30))
        .not_valid_after(now - datetime.timedelta(days=1))  # EXPIRADO
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    (d / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (d / "k.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()))

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"dados,publicos\n1,2\n")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(d / "c.pem", d / "k.pem")
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"https://localhost:{srv.server_address[1]}/x.csv"
    srv.shutdown()


class _Ask:
    def __init__(self, answer, **extra):
        self.answer, self.extra, self.calls = answer, extra, []

    async def invoke(self, args):
        self.calls.append(args)
        return SimpleNamespace(answer=self.answer, **self.extra)


async def test_default_rejects_expired_cert(expired_https):
    res = await HttpCallHandler().invoke({"method": "GET", "url": expired_https})
    assert not res.ok and "certificate" in (res.error or "").lower()


async def test_insecure_requires_confirmation_channel(expired_https):
    res = await HttpCallHandler().invoke({"method": "GET", "url": expired_https, "insecure_tls": True})
    assert not res.ok and "confirmation" in res.error


async def test_insecure_denied_by_user(expired_https):
    ask = _Ask("no")
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True}, ask_user=ask)
    assert not res.ok and "declined" in res.error and len(ask.calls) == 1
    assert "localhost" in ask.calls[0]["prompt"] and ask.calls[0]["kind"] == "choice"


async def test_insecure_approved_fetches_and_flags(expired_https):
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True}, ask_user=_Ask("yes"))
    assert res.ok and "dados,publicos" in res.body and res.tls_verified is False
    assert json.loads(res.to_text())["tls_verified"] is False


async def test_insecure_refuses_credentials_without_asking(expired_https):
    ask = _Ask("yes")
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True,
         "headers": {"Authorization": "Bearer x"}}, ask_user=ask)
    assert not res.ok and "credentials" in res.error and ask.calls == []


async def test_verified_result_has_no_flag(expired_https):
    ok = await HttpCallHandler().invoke({"method": "GET", "url": ""})
    assert "tls_verified" not in json.loads(ok.to_text())


@pytest.fixture
def grants_home(tmp_path, monkeypatch):
    from platform_core import home
    monkeypatch.setattr(home, "root", lambda: tmp_path)
    return tmp_path


async def test_always_saves_grant_and_skips_next_prompt(expired_https, grants_home):
    from platform_core.tools import tls_grants
    ask = _Ask("Sim, sempre neste bot para localhost")
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True}, ask_user=ask)
    assert res.ok and res.tls_verified is False
    assert tls_grants.is_granted("localhost", "main")
    ask2 = _Ask("no")
    res2 = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True}, ask_user=ask2)
    assert res2.ok and ask2.calls == []  # did not ask again


async def test_grant_is_per_host_and_per_bot(expired_https, grants_home):
    from platform_core.tools import tls_grants
    tls_grants.grant("outro.host", "main")
    tls_grants.grant("localhost", "bot-x")
    ask = _Ask("no")
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True}, ask_user=ask)
    assert not res.ok and len(ask.calls) == 1  # another host / another bot do not count


async def test_grant_never_bypasses_credential_refusal(expired_https, grants_home):
    from platform_core.tools import tls_grants
    tls_grants.grant("localhost", "main")
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True,
         "headers": {"Authorization": "Bearer x"}}, ask_user=_Ask("yes"))
    assert not res.ok and "credentials" in (res.error or "")


async def test_once_choice_does_not_persist(expired_https, grants_home):
    from platform_core.tools import tls_grants
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True},
        ask_user=_Ask("Sim, só desta vez"))
    assert res.ok and not tls_grants.is_granted("localhost", "main")


async def test_timeout_is_reported_as_no_answer_not_denial(expired_https):
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True},
        ask_user=_Ask("__timeout__", timed_out=True))
    assert not res.ok and "got no answer" in res.error and "declined" not in res.error


async def test_confirmation_channel_error_is_reported(expired_https):
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True},
        ask_user=_Ask(None, timed_out=False, error="ask_user is unavailable outside a /chat turn"))
    assert not res.ok and "could not ask for confirmation" in res.error


def test_bot_key_resolves_project_of_session(monkeypatch):
    from types import SimpleNamespace

    from platform_core.tools import context_tool, tls_grants
    from platform_core.tools.tls_grants import CURRENT_SESSION_ID

    store = SimpleNamespace(get=lambda sid: SimpleNamespace(project_id="proj-1" if sid == "s1" else None))
    monkeypatch.setattr(context_tool, "_STORE_REF", store)
    tok = CURRENT_SESSION_ID.set("s1")
    try:
        assert tls_grants.bot_key() == "proj-1"
        CURRENT_SESSION_ID.set("s2")
        assert tls_grants.bot_key() == "main"
    finally:
        CURRENT_SESSION_ID.reset(tok)


def test_err_text_never_empty():
    import httpx

    from platform_core.tools.http_call import _err_text

    assert "timeout" in _err_text(httpx.ReadTimeout("")).lower()
    assert _err_text(httpx.ReadError("")).startswith("ReadError")
    assert _err_text(httpx.ConnectError("boom")) == "boom"
    assert _err_text(ValueError("")) == "ValueError"


async def test_download_stall_reports_timeout_not_empty_error(monkeypatch, tmp_path):
    import asyncio

    from platform_core import home
    from platform_core.tools import http_call as hc

    monkeypatch.setattr(home, "root", lambda: tmp_path)
    monkeypatch.setattr(hc, "_DOWNLOAD_TIMEOUT", 0.4)

    async def stall(reader, writer):
        await asyncio.sleep(5)  # accepts the connection and never replies

    srv = await asyncio.start_server(stall, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    try:
        res = await HttpCallHandler().invoke(
            {"method": "GET", "url": f"http://127.0.0.1:{port}/x.csv",
             "insecure_tls": True, "save_to": "inbox/x.csv"}, ask_user=_Ask("yes"))
    finally:
        srv.close()
    assert not res.ok and res.error, "erro vazio"
    assert "timeout" in res.error.lower()


async def test_save_to_keeps_error_body_on_non_2xx(monkeypatch, tmp_path):
    import asyncio

    from platform_core import home

    monkeypatch.setattr(home, "root", lambda: tmp_path)

    async def h(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        body = b'{"message":"No route found"}'
        writer.write(b"HTTP/1.1 500 Internal Server Error\r\nContent-Type: application/json\r\n"
                     b"Content-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
        await writer.drain()
        writer.close()

    srv = await asyncio.start_server(h, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    try:
        res = await HttpCallHandler().invoke(
            {"method": "POST", "url": f"http://127.0.0.1:{port}/general/ncm/export",
             "body": {"a": 1}, "save_to": "inbox/x.json"})
    finally:
        srv.close()
    assert not res.ok and res.status == 500 and res.error == "HTTP 500"
    assert "No route found" in res.body
    assert not (tmp_path / "vault" / "inbox" / "x.json").exists()


@pytest.mark.asyncio
async def test_unresolved_placeholder_fails_before_sending(monkeypatch):
    """`$NAME` without a credential is not sent literally to the API (would give a misleading 401)."""
    monkeypatch.delenv("NOPE_TOKEN", raising=False)
    monkeypatch.setattr("platform_core.secrets.get", lambda name: None)
    r = await HttpCallHandler().invoke(
        {"method": "GET", "url": "http://127.0.0.1:1/x", "headers": {"Authorization": "Bearer $NOPE_TOKEN"}}
    )
    assert r.status is None and not r.ok
    assert "$NOPE_TOKEN" in r.error and "could not be resolved" in r.error
