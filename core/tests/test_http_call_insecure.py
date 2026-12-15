"""http_call insecure_tls: só com confirmação do usuário, sem credenciais."""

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
    assert not res.ok and "confirmação" in res.error


async def test_insecure_denied_by_user(expired_https):
    ask = _Ask("no")
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True}, ask_user=ask)
    assert not res.ok and "recusou" in res.error and len(ask.calls) == 1
    assert "localhost" in ask.calls[0]["prompt"] and ask.calls[0]["kind"] == "confirm"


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
    assert not res.ok and "credenciais" in res.error and ask.calls == []


async def test_verified_result_has_no_flag(expired_https):
    ok = await HttpCallHandler().invoke({"method": "GET", "url": ""})
    assert "tls_verified" not in json.loads(ok.to_text())


async def test_timeout_is_reported_as_no_answer_not_denial(expired_https):
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True},
        ask_user=_Ask("__timeout__", timed_out=True))
    assert not res.ok and "sem resposta" in res.error and "recusou" not in res.error


async def test_confirmation_channel_error_is_reported(expired_https):
    res = await HttpCallHandler().invoke(
        {"method": "GET", "url": expired_https, "insecure_tls": True},
        ask_user=_Ask(None, timed_out=False, error="ask_user is unavailable outside a /chat turn"))
    assert not res.ok and "não foi possível pedir a confirmação" in res.error
