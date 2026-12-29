# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 connector (delegated, per user): OAuth + token custody.

Each user consents once (Authorization Code + PKCE, confidential client). The
REFRESH token is stored Fernet-encrypted in ``m365_tokens``; the access token lives
only in this process' memory. The worker never sees either: it calls
``/internal/m365/*`` and the gateway talks to Graph on the user's behalf.

Nothing here logs a token, a code or an IdP response body.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import httpx

from .graph import GraphClient, GraphError
from .security import decrypt_secret, encrypt_secret

if TYPE_CHECKING:
    from .enterprise import Enterprise
    from .enterprise_config import M365Config

log = logging.getLogger(__name__)


class M365Error(Exception):
    """``code`` is machine-readable; ``detail`` is safe to show to the user."""

    def __init__(self, code: str, detail: str = "", status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.status = status


def _pkce_challenge(verifier: str) -> str:
    import base64

    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


class M365Service:
    def __init__(self, ent: "Enterprise") -> None:
        self._ent = ent
        # user_id -> (token, monotonic expiry, stored refresh token it came from)
        self._access: dict[str, tuple[str, float, str]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    # helpers -------------------------------------------------------------------
    def _secret(self, cfg: "M365Config") -> str:
        value = self._ent.credential_value(cfg.client_secret_credential)
        if not value:
            raise M365Error("no_secret", "client secret not configured", 409)
        return value

    def _enc(self, value: str) -> str:
        return encrypt_secret(self._ent.auth._secret, value)

    def _dec(self, blob: str) -> str:
        return decrypt_secret(self._ent.auth._secret, blob)

    def _token_url(self, cfg: "M365Config") -> str:
        return f"{cfg.login_host}/{cfg.tenant}/oauth2/v2.0/token"

    def redirect_uri(self, cfg: "M365Config", base_url: str) -> str:
        return cfg.redirect_uri or f"{base_url.rstrip('/')}/m365/callback"

    async def _token_request(self, cfg: "M365Config", data: dict[str, str]) -> dict[str, Any]:
        body = {"client_id": cfg.client_id, "client_secret": self._secret(cfg), **data}
        try:
            async with self._ent.http_factory() as http:
                resp = await http.post(self._token_url(cfg), data=body)
        except httpx.HTTPError as exc:
            raise M365Error("idp_unreachable", type(exc).__name__, 502) from exc
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        if resp.status_code != 200 or not isinstance(payload, dict) or not payload.get("access_token"):
            # only the OAuth error *code* (e.g. invalid_grant) leaves here, never the description
            err = str(payload.get("error") or "") if isinstance(payload, dict) else ""
            raise M365Error("token_rejected", err or f"HTTP {resp.status_code}", 400)
        return payload

    # connect flow -------------------------------------------------------------------
    def begin(self, user_id: str, base_url: str) -> str:
        cfg = self._ent.m365_config()
        if not cfg.ready:
            raise M365Error("not_enabled", "Microsoft 365 connector is off", 404)
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        redirect = self.redirect_uri(cfg, base_url)
        self._ent.estore.m365_put_state(state, user_id, verifier, redirect)
        query = urlencode(
            {
                "client_id": cfg.client_id,
                "response_type": "code",
                "redirect_uri": redirect,
                "response_mode": "query",
                "scope": " ".join(cfg.scopes),
                "state": state,
                "code_challenge": _pkce_challenge(verifier),
                "code_challenge_method": "S256",
                "prompt": "select_account",
            }
        )
        return f"{cfg.login_host}/{cfg.tenant}/oauth2/v2.0/authorize?{query}"

    async def complete(self, code: str, state: str) -> str:
        """Finishes the consent. Returns the user id the state was issued to."""
        cfg = self._ent.m365_config()
        if not cfg.ready:
            raise M365Error("not_enabled", "Microsoft 365 connector is off", 404)
        row = self._ent.estore.m365_pop_state(state)
        if row is None:
            raise M365Error("state", "invalid or expired state")
        user_id = str(row["user_id"])
        user = self._ent.store.get_user(user_id)
        if not user or user["status"] != "active":
            raise M365Error("user_inactive", "account not active", 403)
        data = await self._token_request(
            cfg,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": str(row["redirect_uri"]),
                "code_verifier": str(row["verifier"]),
            },
        )
        refresh = str(data.get("refresh_token") or "")
        if not refresh:
            raise M365Error("no_refresh_token", "offline_access was not granted")
        access = str(data["access_token"])
        upn = ""
        try:
            async with self._ent.http_factory() as http:
                me = await GraphClient(
                    http, tenant=cfg.tenant, client_id=cfg.client_id, client_secret="",
                    login_host=cfg.login_host, graph_base=cfg.graph_base,
                    token_provider=_const(access),
                ).get_json("/me?$select=userPrincipalName")
            upn = str(me.get("userPrincipalName") or "")
        except GraphError:
            pass  # cosmetic: the connection is valid without it
        blob = self._enc(refresh)
        self._ent.estore.m365_save_token(user_id, blob, str(data.get("scope") or " ".join(cfg.scopes)), upn)
        self._cache(user_id, data, blob)
        return user_id

    def _cache(self, user_id: str, data: dict[str, Any], blob: str) -> None:
        ttl = int(data.get("expires_in") or 3600)
        # keyed by the stored token too: a disconnect or reconnect in another process drops it
        self._access[user_id] = (str(data["access_token"]), time.monotonic() + ttl, blob)

    # status / disconnect --------------------------------------------------------------
    def status(self, user_id: str) -> dict[str, Any]:
        cfg = self._ent.m365_config()
        row = self._ent.estore.m365_get_token(user_id)
        scopes = str(row["scopes"]).split() if row else []
        return {
            "enabled": cfg.ready,
            "connected": row is not None,
            "upn": row["upn"] if row else "",
            "can_write": cfg.allow_write and any(s.lower().startswith("mail.send") for s in scopes),
            "write_allowed_by_admin": cfg.allow_write,
        }

    def has_scope(self, user_id: str, scope: str) -> bool:
        """Did THIS user consent to ``scope``? (Microsoft may return it as a full URL.)"""
        row = self._ent.estore.m365_get_token(user_id)
        if not row:
            return False
        have = {x.rsplit("/", 1)[-1].lower() for x in str(row["scopes"]).split()}
        return scope.lower() in have

    def disconnect(self, user_id: str) -> bool:
        self._access.pop(user_id, None)
        return self._ent.estore.m365_delete_token(user_id)

    # delegated Graph ------------------------------------------------------------------
    async def _access_token(self, user_id: str) -> str:
        async with self._locks.setdefault(user_id, asyncio.Lock()):
            cfg = self._ent.m365_config()
            for attempt in (1, 2):
                row = self._ent.estore.m365_get_token(user_id)
                if not cfg.ready or row is None:
                    self._access.pop(user_id, None)
                    raise M365Error("not_connected", "Microsoft 365 is not connected", 409)
                blob = str(row["refresh_token_enc"])
                cached = self._access.get(user_id)
                if cached and cached[2] == blob and time.monotonic() < cached[1] - 60:
                    return cached[0]
                try:
                    data = await self._token_request(
                        cfg,
                        {
                            "grant_type": "refresh_token",
                            "refresh_token": self._dec(blob),
                            "scope": str(row["scopes"]) or " ".join(cfg.scopes),
                        },
                    )
                    break
                except M365Error as exc:
                    if exc.detail not in ("invalid_grant", "interaction_required"):
                        raise
                    current = self._ent.estore.m365_get_token(user_id)
                    if attempt == 1 and current and current["refresh_token_enc"] != blob:
                        continue  # another process rotated it meanwhile
                    # revoked / expired / password changed: force a fresh consent
                    self._access.pop(user_id, None)
                    self._ent.estore.m365_drop_dead_token(user_id, blob)
                    raise M365Error("not_connected", "Microsoft 365 session expired; reconnect", 409) from exc
            new_refresh = str(data.get("refresh_token") or "")
            if new_refresh:  # rotation
                new_blob = self._enc(new_refresh)
                self._ent.estore.m365_rotate_token(user_id, blob, new_blob)
                blob = new_blob
            self._cache(user_id, data, blob)
            return str(data["access_token"])

    def graph_for(self, http: httpx.AsyncClient, user_id: str) -> GraphClient:
        """Graph client acting as ``user_id``. The caller owns ``http``."""
        cfg = self._ent.m365_config()

        async def _provider() -> str:
            user = self._ent.store.get_user(user_id)
            if not user or user["status"] != "active":
                raise M365Error("user_inactive", "account not active", 403)
            return await self._access_token(user_id)

        return GraphClient(
            http, tenant=cfg.tenant, client_id=cfg.client_id, client_secret="",
            login_host=cfg.login_host, graph_base=cfg.graph_base, token_provider=_provider,
        )


def _const(token: str):
    async def _p() -> str:
        return token

    return _p
