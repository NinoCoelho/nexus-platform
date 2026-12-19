# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Security primitives — argon2, short-lived JWT, token hashes."""

from __future__ import annotations

import datetime as _dt
import hashlib
import secrets

import jwt as pyjwt
from argon2 import PasswordHasher

_ph = PasswordHasher()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(hash_value: str, password: str) -> bool:
    try:
        _ph.verify(hash_value, password)
        return True
    except Exception:
        return False


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def gen_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def mint_jwt(
    secret: str, user_id: str, session_id: str, ttl_minutes: int
) -> tuple[str, str]:
    """Mints a short-lived JWT (invariant no. 10: 15–30 min, revocable via sessions)."""
    now = _dt.datetime.now(_dt.UTC)
    exp = now + _dt.timedelta(minutes=ttl_minutes)
    token = pyjwt.encode(
        {"sub": user_id, "jti": session_id, "iat": now, "exp": exp},
        secret,
        algorithm="HS256",
    )
    return token, exp.isoformat()


def verify_jwt(secret: str, token: str) -> dict | None:
    try:
        return pyjwt.decode(token, secret, algorithms=["HS256"])
    except Exception:
        return None


def fernet_for(secret: str):
    """Fernet derived from the gateway secret — site secrets encrypted at rest."""
    import base64

    from cryptography.fernet import Fernet

    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_secret(secret: str, value: str) -> str:
    """Encrypts a secret with the gateway's Fernet — SAME mechanism as the
    site credentials (routes_credentials). The plaintext only exists in the
    request; what touches the DB is the ciphertext. Helper exposed here because
    routes_providers (key store) and llm_proxy (auth resolution)
    need the encrypt/decrypt pair without importing each other (cycle)."""
    return fernet_for(secret).encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret(secret: str, enc: str) -> str:
    """Decrypts a gateway secret. Raises the Fernet exception when the
    ciphertext is unreadable (e.g. rotated secret) — the caller decides the
    grace (the proxy proceeds without Authorization and the upstream returns 401)."""
    return fernet_for(secret).decrypt(enc.encode("utf-8")).decode("utf-8")


# Devices paired by code (Chrome extension, iOS app): their token is NOT a
# credential for the general API — it only exchanges for a short-lived JWT on the client's renewal route.
PAIRED_CLIENT_KINDS = ("chrome", "ios")
