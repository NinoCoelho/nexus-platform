# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""TLS helper: complete a server's incomplete certificate chain via AIA.

Some public hosts (notably Brazilian gov sites) send only the leaf certificate
and omit the intermediate CA. Browsers recover by following the leaf's
Authority Information Access (AIA) ``caIssuers`` URL; OpenSSL clients
(httpx, DuckDB httpfs) do not, and fail with "unable to get local issuer
certificate". ``context_for`` does what the browser does: fetch the missing
intermediate and trust it *in addition to* the normal CA bundle. Verification
stays on -- the chain must still end at a trusted root.
"""

from __future__ import annotations

import logging
import ssl
from urllib.parse import urlparse

import certifi
import httpx

log = logging.getLogger(__name__)
_CACHE: dict[str, ssl.SSLContext] = {}


def _aia_urls(leaf_der: bytes) -> list[str]:
    from cryptography import x509
    from cryptography.x509.oid import AuthorityInformationAccessOID, ExtensionOID

    cert = x509.load_der_x509_certificate(leaf_der)
    try:
        ext = cert.extensions.get_extension_for_oid(
            ExtensionOID.AUTHORITY_INFORMATION_ACCESS
        ).value
    except x509.ExtensionNotFound:
        return []
    return [
        d.access_location.value
        for d in ext
        if d.access_method == AuthorityInformationAccessOID.CA_ISSUERS
        and d.access_location.value.startswith("http")
    ]


def _fetch_pem(url: str) -> str | None:
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding

    try:
        data = httpx.get(url, timeout=15.0, follow_redirects=True).content
        try:
            cert = x509.load_der_x509_certificate(data)
        except ValueError:
            cert = x509.load_pem_x509_certificate(data)
        return cert.public_bytes(Encoding.PEM).decode("ascii")
    except Exception as exc:  # noqa: BLE001 - best effort
        log.warning("AIA fetch failed for %s: %s", url, exc)
        return None


def context_for(url: str) -> ssl.SSLContext | None:
    """Return a verifying SSLContext with the host's missing intermediate added.

    ``None`` when the chain can't be completed (caller keeps the original error).
    """
    p = urlparse(url)
    if p.scheme != "https" or not p.hostname:
        return None
    host, port = p.hostname, p.port or 443
    key = f"{host}:{port}"
    if key in _CACHE:
        return _CACHE[key]
    try:
        leaf_pem = ssl.get_server_certificate((host, port), timeout=15)
        leaf_der = ssl.PEM_cert_to_DER_cert(leaf_pem)
        pems = [pem for u in _aia_urls(leaf_der) if (pem := _fetch_pem(u))]
    except Exception as exc:  # noqa: BLE001
        log.warning("could not read chain for %s: %s", key, exc)
        return None
    if not pems:
        return None
    ctx = ssl.create_default_context(cafile=certifi.where())
    for pem in pems:
        ctx.load_verify_locations(cadata=pem)
    _CACHE[key] = ctx
    return ctx
