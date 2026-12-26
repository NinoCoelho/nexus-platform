# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Google connector (delegated, several accounts per user): OAuth + token custody.

Same model as ``m365.py``: Authorization Code + PKCE with a confidential client, the
REFRESH token Fernet-encrypted in ``google_accounts``, the access token only in this
process' memory, and a worker that never sees either.

What differs from Microsoft:
* a user may connect several accounts, keyed by Google's stable ``sub`` (an address can
  change; the e-mail is what people and tools use to name the account);
* consent is granular: the user may untick scopes, so ``scopes`` stores what was granted;
* a dead grant keeps its row (``state='reconnect'``) so the user sees which account it was;
* revoking at Google removes the whole project's access to that Google account, so it is
  done only when no other user of this gateway holds a grant for the same account.

Nothing here logs a token, a code or a Google response body.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import httpx

from .google_client import GoogleClient
from .m365 import _pkce_challenge
from .security import decrypt_secret, encrypt_secret

if TYPE_CHECKING:
    from .enterprise import Enterprise
    from .enterprise_config import GoogleConfig

log = logging.getLogger(__name__)


class GoogleError(Exception):
    """``code`` is machine-readable; ``detail`` is safe to show to the user."""

    def __init__(self, code: str, detail: str = "", status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.status = status


def _nonce_hash(nonce: str) -> str:
    return hashlib.sha256(nonce.encode()).hexdigest()


class GoogleService:
    def __init__(self, ent: "Enterprise") -> None:
        self._ent = ent
        # (user_id, sub) -> (access token, monotonic expiry, the refresh blob it came from)
        self._access: dict[tuple[str, str], tuple[str, float, str]] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    # helpers -------------------------------------------------------------------
    def _config(self) -> "GoogleConfig":
        cfg = self._ent.google_config()
        if not cfg.ready:
            raise GoogleError("not_enabled", "Google connector is off", 404)
        return cfg

    def _enc(self, value: str) -> str:
        return encrypt_secret(self._ent.auth._secret, value)

    def _dec(self, blob: str) -> str:
        return decrypt_secret(self._ent.auth._secret, blob)

    def redirect_uri(self, cfg: "GoogleConfig", base_url: str) -> str:
        return cfg.redirect_uri or f"{base_url.rstrip('/')}/google/callback"

    async def _token_request(self, cfg: "GoogleConfig", data: dict[str, str]) -> dict[str, Any]:
        secret = self._ent.credential_value(cfg.client_secret_credential)
        if not secret:
            raise GoogleError("no_secret", "client secret not configured", 409)
        body = {"client_id": cfg.client_id, "client_secret": secret, **data}
        try:
            async with self._ent.http_factory() as http:
                resp = await http.post(cfg.token_url, data=body)
        except httpx.HTTPError as exc:
            raise GoogleError("idp_unreachable", type(exc).__name__, 502) from exc
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        if resp.status_code != 200 or not isinstance(payload, dict) or not payload.get("access_token"):
            # only the OAuth error *code* (e.g. invalid_grant) leaves here, never the description
            err = str(payload.get("error") or "") if isinstance(payload, dict) else ""
            raise GoogleError("token_rejected", err or f"HTTP {resp.status_code}", 400)
        return payload

    async def _userinfo(self, cfg: "GoogleConfig", access: str) -> dict[str, Any]:
        try:
            async with self._ent.http_factory() as http:
                resp = await http.get(cfg.userinfo_url, headers={"Authorization": f"Bearer {access}"})
            info = resp.json() if resp.status_code == 200 else {}
        except (httpx.HTTPError, ValueError) as exc:
            raise GoogleError("idp_unreachable", type(exc).__name__, 502) from exc
        if not isinstance(info, dict) or not info.get("sub") or not info.get("email"):
            raise GoogleError("no_identity", "Google did not identify the account")
        return info

    # connect flow -------------------------------------------------------------------
    def begin(self, user_id: str, base_url: str, *, login_hint: str = "") -> tuple[str, str]:
        """Returns ``(consent URL, browser nonce)``. The nonce goes into an HttpOnly cookie and
        must come back to the callback: otherwise a consent link sent to somebody else would
        attach THEIR Google account to this user."""
        cfg = self._config()
        accounts = self._ent.estore.google_accounts(user_id)
        known = any(a["email"].casefold() == login_hint.casefold() for a in accounts) if login_hint else False
        if len(accounts) >= cfg.max_accounts_per_user and not known:
            raise GoogleError("too_many_accounts", "account limit reached", 409)
        state, verifier, nonce = (secrets.token_urlsafe(n) for n in (24, 48, 32))
        redirect = self.redirect_uri(cfg, base_url)
        self._ent.estore.google_put_state(state, user_id, verifier, _nonce_hash(nonce), redirect)
        params = {
            "client_id": cfg.client_id,
            "response_type": "code",
            "redirect_uri": redirect,
            "scope": " ".join(cfg.scopes),
            "state": state,
            "code_challenge": _pkce_challenge(verifier),
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent select_account",  # consent: without it a refresh token comes only once
        }
        if known:
            params |= {"login_hint": login_hint, "prompt": "consent"}
        return f"{cfg.auth_url}?{urlencode(params)}", nonce

    async def complete(self, code: str, state: str, nonce: str) -> str:
        """Finishes the consent. Returns the connected account's e-mail."""
        cfg = self._config()
        row = self._ent.estore.google_pop_state(state)
        if row is None:
            raise GoogleError("state", "invalid or expired state")
        if not nonce or not hmac.compare_digest(_nonce_hash(nonce), str(row["nonce_hash"])):
            raise GoogleError("wrong_browser", "the consent was started in another browser", 403)
        user_id = str(row["user_id"])
        self._require_active(user_id)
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
            raise GoogleError("no_refresh_token", "offline access was not granted")
        granted = set(str(data.get("scope") or "").split())
        if not granted & set(cfg.api_scopes):
            raise GoogleError("nothing_granted", "no permission was granted")
        info = await self._userinfo(cfg, str(data["access_token"]))
        self._require_active(user_id)  # may have been disabled while Google answered
        sub, blob = str(info["sub"]), self._enc(refresh)
        saved = self._ent.estore.google_save_account(
            user_id, sub, email=str(info["email"]), hd=str(info.get("hd") or ""), refresh_enc=blob,
            scopes=" ".join(sorted(granted)), max_accounts=cfg.max_accounts_per_user,
        )
        if not saved:
            raise GoogleError("too_many_accounts", "account limit reached", 409)
        self._cache(user_id, sub, data, blob)
        return str(info["email"])

    def _require_active(self, user_id: str) -> None:
        user = self._ent.store.get_user(user_id)
        if not user or user["status"] != "active":
            raise GoogleError("user_inactive", "account not active", 403)

    def _cache(self, user_id: str, sub: str, data: dict[str, Any], blob: str) -> None:
        ttl = int(data.get("expires_in") or 3600)
        self._access[(user_id, sub)] = (str(data["access_token"]), time.monotonic() + ttl, blob)

    # status / accounts -----------------------------------------------------------------
    def status(self, user_id: str) -> dict[str, Any]:
        cfg = self._ent.google_config()
        return {
            "enabled": cfg.ready,
            "write_allowed_by_admin": cfg.allow_write,
            "max_accounts": cfg.max_accounts_per_user,
            "accounts": [
                {
                    "id": a["sub"],
                    "email": a["email"],
                    "workspace": bool(a["hd"]),
                    "is_default": bool(a["is_default"]),
                    "state": a["state"],
                    # what the current configuration needs and this account did not grant
                    "missing": self.missing_scopes(a),
                }
                for a in self._ent.estore.google_accounts(user_id)
            ],
        }

    def missing_scopes(self, account: dict[str, Any]) -> list[str]:
        have = set(str(account["scopes"]).split())
        return [s.rsplit("/", 1)[-1] for s in self._ent.google_config().api_scopes if s not in have]

    async def disconnect(self, user_id: str, sub: str) -> bool:
        store = self._ent.estore
        row = store.google_get_account(user_id, sub)
        if row is None:
            return False
        store.google_delete_account(user_id, sub)  # local first: Google being down never blocks it
        self._access.pop((user_id, sub), None)
        self._locks.pop((user_id, sub), None)
        if row["refresh_token_enc"] and not store.google_sub_in_use(sub):
            try:
                async with self._ent.http_factory() as http:
                    await http.post(
                        self._ent.google_config().revoke_url,
                        data={"token": self._dec(str(row["refresh_token_enc"]))},
                    )
            except Exception as exc:  # noqa: BLE001 — best effort; the local token is already gone
                log.info("google: revoke not delivered (%s)", type(exc).__name__)
        return True

    def resolve(self, user_id: str, account: str, *, write: bool) -> dict[str, Any]:
        """Which connected account a call acts as. Reads fall back to the default account; a
        write never guesses when there is more than one."""
        rows = self._ent.estore.google_accounts(user_id)
        if not rows:
            raise GoogleError("not_connected", "no Google account is connected", 409)
        emails = ", ".join(a["email"] for a in rows)
        if account:
            hit = next((a for a in rows if a["email"].casefold() == account.strip().casefold()), None)
            if hit is None:
                raise GoogleError("account_not_connected", f"account not connected; connected: {emails}", 404)
            return hit
        if write and len(rows) > 1:
            raise GoogleError("account_required", f"say which account to use: {emails}", 409)
        return rows[0]  # the default account comes first

    def client(self, http: httpx.AsyncClient, user_id: str, row: dict[str, Any]) -> GoogleClient:
        """API client acting as that account. The caller owns ``http``."""
        return GoogleClient(
            http, lambda: self.access_token(user_id, row["sub"]), row,
            max_bytes=self._ent.google_config().max_attachment_mb * 1_048_576,
        )

    # delegated access -------------------------------------------------------------------
    async def access_token(self, user_id: str, sub: str) -> str:
        self._require_active(user_id)
        key = (user_id, sub)
        async with self._locks.setdefault(key, asyncio.Lock()):
            cfg = self._config()
            row = self._ent.estore.google_get_account(user_id, sub)
            if row is None or not row["refresh_token_enc"]:
                self._access.pop(key, None)
                raise GoogleError("not_connected", "this Google account is not connected; reconnect it", 409)
            blob = str(row["refresh_token_enc"])
            cached = self._access.get(key)
            if cached and cached[2] == blob and time.monotonic() < cached[1] - 60:
                return cached[0]
            try:
                data = await self._token_request(
                    cfg, {"grant_type": "refresh_token", "refresh_token": self._dec(blob)})
            except GoogleError as exc:
                if exc.detail == "invalid_grant":  # revoked, expired or password changed
                    self._access.pop(key, None)
                    self._ent.estore.google_mark_reconnect(user_id, sub, blob)
                    raise GoogleError("not_connected", "the Google session expired; reconnect", 409) from exc
                raise
            fresh = str(data.get("refresh_token") or "")
            if fresh:  # Google normally does not rotate, but may
                new_blob = self._enc(fresh)
                self._ent.estore.google_rotate_token(user_id, sub, blob, new_blob)
                blob = new_blob
            self._cache(user_id, sub, data, blob)
            return str(data["access_token"])
