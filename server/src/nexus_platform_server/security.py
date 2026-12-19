# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Primitivas de segurança — argon2, JWT curto, hashes de token."""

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
    """Minta um JWT curto (invariante nº 10: 15–30 min, revogável via sessions)."""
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
    """Fernet derivado do secret do gateway — segredos de site cifrados em repouso."""
    import base64

    from cryptography.fernet import Fernet

    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_secret(secret: str, value: str) -> str:
    """Cifra um segredo com o Fernet do gateway — MESMO mecanismo das
    credenciais de site (routes_credentials). O plaintext só existe no
    request; o que toca o DB é o ciphertext. Helper exposto aqui porque
    routes_providers (store da key) e llm_proxy (resolução da auth)
    precisam do par cifra/decifra sem importar um ao outro (ciclo)."""
    return fernet_for(secret).encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret(secret: str, enc: str) -> str:
    """Decifra um segredo do gateway. Levanta exceção do Fernet quando o
    ciphertext é ilegível (ex.: secret rotacionado) — o chamador decide a
    graça (o proxy segue sem Authorization e o upstream devolve 401)."""
    return fernet_for(secret).decrypt(enc.encode("utf-8")).decode("utf-8")


# Dispositivos pareados por código (extensão Chrome, app iOS): o token deles NÃO é
# credencial da API geral — só troca por um JWT curto na rota de renovação do cliente.
PAIRED_CLIENT_KINDS = ("chrome", "ios")
