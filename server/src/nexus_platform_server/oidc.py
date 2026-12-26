# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""OIDC login with Entra ID — Authorization Code + PKCE (augments the password).

Security, in order of checking in the callback:
  1. single-use `state` (oidc_states table, 10 min TTL) — anti-CSRF/replay;
  2. code exchange with client_secret (org credential, write-only) + PKCE S256;
  3. id_token: alg RS256 only, signature via the issuer's JWKS, `iss` == issuer from the
     configured tenant's metadata, `aud` == client_id, `exp`/`nbf`, `nonce`
     (constant-time comparison) and `tid` == the issuer's tenant;
  4. email domain on the allowlist (empty = nobody: fail closed);
  5. account: links by (tid, oid) → by email (optional) → JIT (optional);
  6. Entra groups → platform plan/role; session delivered via a single-use
     handoff code (the JWT never travels in a URL).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import jwt

from .enterprise_config import OidcConfig
from .graph import GraphClient, GraphError

if TYPE_CHECKING:
    from .enterprise import Enterprise

log = logging.getLogger(__name__)

_META_TTL = 3600
_JWKS_MIN_REFETCH = 60.0
_GUID_RE = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")


class OidcError(Exception):
    """`code` is a short identifier that is safe to show to the browser."""

    def __init__(self, code: str, detail: str = "", status: int = 400) -> None:
        super().__init__(detail or code)
        self.code = code
        self.status = status


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def pkce_challenge(verifier: str) -> str:
    return _b64url(hashlib.sha256(verifier.encode("ascii")).digest())


REAUTH_SKEW_S = 60  # tolerated clock drift between Entra and the gateway


class OidcService:
    def __init__(self, ent: "Enterprise") -> None:
        self._ent = ent
        self._meta: dict[str, tuple[float, dict[str, Any]]] = {}
        self._jwks: dict[str, tuple[float, float, dict[str, Any]]] = {}  # uri → (fetched, last_try, keys)

    # --- metadata / JWKS ---------------------------------------------------
    async def _metadata(self, cfg: OidcConfig) -> dict[str, Any]:
        key = cfg.authority_url
        hit = self._meta.get(key)
        if hit and time.monotonic() - hit[0] < _META_TTL:
            return hit[1]
        try:
            async with self._ent.http_factory() as http:
                resp = await http.get(f"{key}/.well-known/openid-configuration")
            meta = resp.json() if resp.status_code == 200 else {}
        except Exception as exc:
            raise OidcError("idp_unreachable", type(exc).__name__, 502) from exc
        needed = ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri")
        if not isinstance(meta, dict) or not all(meta.get(k) for k in needed):
            raise OidcError("idp_metadata", "metadata incompleta", 502)
        self._meta[key] = (time.monotonic(), meta)
        return meta

    async def _signing_key(self, jwks_uri: str, kid: str) -> Any:
        now = time.monotonic()
        cached = self._jwks.get(jwks_uri)

        def _find(doc: dict[str, Any]) -> Any:
            for jwk in doc.get("keys", []):
                if jwk.get("kid") == kid and jwk.get("kty") == "RSA":
                    return jwt.PyJWK.from_dict(jwk).key
            return None

        if cached and now - cached[0] < _META_TTL:
            key = _find(cached[2])
            if key is not None:
                return key
            # unknown kid (rotation): refetch, at most 1×/min (anti-DoS to the IdP)
            if now - cached[1] < _JWKS_MIN_REFETCH:
                raise OidcError("token_invalid", "unknown kid")
        try:
            async with self._ent.http_factory() as http:
                resp = await http.get(jwks_uri)
            doc = resp.json() if resp.status_code == 200 else {}
        except Exception as exc:
            raise OidcError("idp_unreachable", type(exc).__name__, 502) from exc
        if not isinstance(doc, dict):
            raise OidcError("idp_metadata", "invalid JWKS", 502)
        self._jwks[jwks_uri] = (now, now, doc)
        key = _find(doc)
        if key is None:
            raise OidcError("token_invalid", "unknown kid")
        return key

    # --- fluxo -------------------------------------------------------------
    def redirect_uri(self, cfg: OidcConfig, base_url: str) -> str:
        return cfg.redirect_uri or f"{base_url.rstrip('/')}/auth/oidc/callback"

    async def begin(
        self, base_url: str, client: str = "", extra: dict[str, str] | None = None
    ) -> str:
        cfg = self._ent.oidc_config()
        if not cfg.ready:
            raise OidcError("not_enabled", "OIDC desligado", 404)
        meta = await self._metadata(cfg)
        state, nonce, verifier = (secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48))
        redirect = self.redirect_uri(cfg, base_url)
        self._ent.estore.put_state(state, nonce, verifier, redirect, client)
        query = urlencode(
            {
                "client_id": cfg.client_id,
                "response_type": "code",
                "redirect_uri": redirect,
                "response_mode": "query",
                "scope": "openid profile email",
                "state": state,
                "nonce": nonce,
                "code_challenge": pkce_challenge(verifier),
                "code_challenge_method": "S256",
                **(extra or {}),
            }
        )
        return f"{meta['authorization_endpoint']}?{query}"

    async def complete(self, code: str, state: str, user_agent: str) -> str:
        """Callback → handoff code (single use). Raises OidcError."""
        cfg, claims = await self._redeem(code, state)
        identity = await self._identity_from_claims(cfg, claims)
        user_id = self._resolve_user(cfg, identity)
        if identity["groups"] is not None:
            self.sync_user_groups(user_id, identity["groups"])
        return self._ent.estore.new_handoff(user_id, user_agent)

    async def confirm_identity(self, code: str, state: str, user_id: str, since: float) -> None:
        """Step-up of an ALREADY logged-in user: same Entra identity, signed in after `since`.

        No session, provisioning or group sync. `prompt=login` can be stripped from the URL by
        whoever holds the browser, so only the signed `auth_time` proves a fresh sign-in.
        """
        _, claims = await self._redeem(code, state)
        linked = self._ent.estore.get_identity(user_id)
        oid = str(claims.get("oid") or claims.get("sub")).lower()
        if (
            not linked
            or str(linked["oid"]).lower() != oid
            or str(linked["tid"]).lower() != str(claims.get("tid") or "").lower()
        ):
            raise OidcError("reauth_identity_mismatch", "signed in with another account", 403)
        auth_time = claims.get("auth_time")
        if not isinstance(auth_time, (int, float)):
            raise OidcError("reauth_no_auth_time", "auth_time claim missing", 403)
        if auth_time < since - REAUTH_SKEW_S:
            raise OidcError("reauth_not_fresh", "no fresh sign-in", 403)

    async def _redeem(self, code: str, state: str) -> tuple[OidcConfig, dict[str, Any]]:
        """Consumes the state, exchanges the code and validates the ID token."""
        cfg = self._ent.oidc_config()
        if not cfg.ready:
            raise OidcError("not_enabled", "OIDC desligado", 404)
        saved = self._ent.estore.pop_state(state)
        if saved is None:
            raise OidcError("state", "state invalid, expired or reused")
        meta = await self._metadata(cfg)
        secret = self._ent.credential_value(cfg.client_secret_credential)
        if not secret:
            raise OidcError("config", "app secret not configured", 503)
        try:
            async with self._ent.http_factory() as http:
                resp = await http.post(
                    meta["token_endpoint"],
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": saved["redirect_uri"],
                        "client_id": cfg.client_id,
                        "client_secret": secret,
                        "code_verifier": saved["verifier"],
                    },
                )
        except Exception as exc:
            raise OidcError("idp_unreachable", type(exc).__name__, 502) from exc
        if resp.status_code != 200:
            raise OidcError("exchange", f"code exchange rejected (HTTP {resp.status_code})")
        id_token = str(resp.json().get("id_token") or "")
        if not id_token:
            raise OidcError("token_invalid", "id_token missing")
        return cfg, await self.validate_id_token(cfg, meta, id_token, saved["nonce"])

    async def validate_id_token(
        self, cfg: OidcConfig, meta: dict[str, Any], token: str, nonce: str
    ) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise OidcError("token_invalid", "unreadable header") from exc
        if header.get("alg") != "RS256":
            raise OidcError("token_invalid", "algorithm not allowed")
        key = await self._signing_key(meta["jwks_uri"], str(header.get("kid") or ""))
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=cfg.client_id,
                issuer=meta["issuer"],
                leeway=60,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise OidcError("token_expired", "id_token expired") from exc
        except jwt.PyJWTError as exc:
            raise OidcError("token_invalid", type(exc).__name__) from exc
        got = str(claims.get("nonce") or "")
        if not got or not hmac.compare_digest(got.encode(), nonce.encode()):
            raise OidcError("token_invalid", "nonce mismatch")
        iss_tid = _GUID_RE.search(str(meta["issuer"]))
        tid = str(claims.get("tid") or "")
        if iss_tid and tid.lower() != iss_tid.group(0).lower():
            raise OidcError("token_invalid", "tid does not match the issuer")
        if not claims.get("oid") and not claims.get("sub"):
            raise OidcError("token_invalid", "missing oid/sub")
        return claims

    async def _identity_from_claims(self, cfg: OidcConfig, claims: dict[str, Any]) -> dict[str, Any]:
        upn = str(claims.get("preferred_username") or claims.get("upn") or "").strip().lower()
        email = str(claims.get("email") or upn).strip().lower()
        login_name = upn or email
        if "@" not in login_name:
            raise OidcError("token_invalid", "missing email/UPN")
        domain = login_name.rsplit("@", 1)[1]
        if domain not in cfg.allowed_domains:  # vazia = nega todos
            raise OidcError("domain", "domain not allowed")
        oid = str(claims.get("oid") or claims.get("sub")).lower()
        groups: list[str] | None = [str(g).lower() for g in claims.get("groups", []) if isinstance(g, str)]
        names = claims.get("_claim_names")
        if isinstance(names, dict) and "groups" in names:  # overage (>200 grupos)
            found = await self._groups_via_graph(oid)
            groups = None if found is None and not groups else found or groups
        return {
            "tid": str(claims.get("tid") or "").lower(),
            "oid": oid,
            "upn": upn or login_name,
            "email": email or login_name,
            "login_name": login_name,
            "groups": groups,
        }

    async def _groups_via_graph(self, oid: str) -> list[str] | None:
        """None = Graph is failing right now (throttled, down): unknown, which must not be read as
        "in no group" and take a role away. A refusal (no permission, bad secret) still is []."""
        try:
            async with self._ent.http_factory() as http:
                graph = self._ent.directory_graph(http)
                if graph is None:
                    return []
                return await self.member_groups(graph, oid)
        except GraphError as exc:
            log.warning("oidc: group overage without resolution via Graph (%s)", exc)
            return None if exc.status in (0, 429) or exc.status >= 500 else []

    @staticmethod
    async def member_groups(graph: GraphClient, oid: str) -> list[str]:
        resp = await graph.request(
            "POST", f"/users/{oid}/getMemberObjects", json={"securityEnabledOnly": False}, retry_429=True
        )
        if resp.status_code != 200:
            raise GraphError(f"getMemberObjects HTTP {resp.status_code}", resp.status_code)
        return [str(g).lower() for g in resp.json().get("value", [])]

    # --- contas ------------------------------------------------------------
    def _resolve_user(self, cfg: OidcConfig, ident: dict[str, Any]) -> str:
        ent = self._ent
        store = ent.store
        existing = ent.estore.get_identity_by_oid(ident["tid"], ident["oid"])
        user: dict[str, Any] | None = None
        if existing:
            user = store.get_user(existing["user_id"])
        if user is None:
            by_email = store.get_user_by_email(ident["login_name"]) or (
                store.get_user_by_email(ident["email"]) if ident["email"] else None
            )
            if by_email is not None:
                if not cfg.link_existing:
                    raise OidcError("not_linked", "email already registered and linking is turned off", 403)
                if by_email["role"] == "master" and not cfg.link_master:
                    raise OidcError("master_link", "master accounts are not linked by email", 403)
                if ent.estore.get_identity(str(by_email["id"])):
                    raise OidcError("not_linked", "account already linked to another Entra identity", 403)
                user = by_email
            elif cfg.auto_provision:
                user = ent.auth.create_user(
                    email=ident["login_name"],
                    password=secrets.token_urlsafe(32),  # unusable: the account only signs in via OIDC
                    role="user",
                    plan_id=None,
                )
            else:
                raise OidcError("not_provisioned", "account not provisioned", 403)
        if user["status"] != "active":
            raise OidcError("disabled", "conta desativada", 403)
        ent.estore.upsert_identity(
            str(user["id"]), ident["tid"], ident["oid"], ident["upn"], ident["email"], ident["groups"]
        )
        return str(user["id"])

    def sync_user_groups(self, user_id: str, groups: list[str]) -> None:
        """Entra → platform plan/role (login and directory job)."""
        ent = self._ent
        mapped = [m for m in ent.estore.list_group_map() if m["entra_group_id"] in set(groups)]
        user = ent.store.get_user(user_id)
        ident = ent.estore.get_identity(user_id)
        if not user or not ident:
            return
        plan_ids = [m["plan_id"] for m in mapped if m["plan_id"]]
        if plan_ids and plan_ids[0] != user.get("plan_id") and ent.store.get_plan(plan_ids[0]):
            ent.store.set_user_group(user_id, plan_ids[0])
        wants_editor = any(m["grant_role"] == "kb-editor" for m in mapped)
        if user["role"] == "user" and wants_editor:
            ent.estore.set_user_role(user_id, "kb-editor")
            ent.estore.set_role_managed(user_id, True)
        elif user["role"] == "kb-editor" and ident["role_managed"] and not wants_editor:
            ent.estore.set_user_role(user_id, "user")  # only demotes what OIDC granted
            ent.estore.set_role_managed(user_id, False)

    def consume_user(self, code: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """Single-use handoff → (active user, handoff row). Raises OidcError."""
        row = self._ent.estore.consume_handoff(code)
        if row is None:
            raise OidcError("handoff", "code invalid, expired or already used", 401)
        user = self._ent.store.get_user(str(row["user_id"]))
        if not user or user["status"] != "active":
            raise OidcError("disabled", "conta desativada", 403)
        return user, row

    def exchange(self, code: str, user_agent: str) -> dict[str, Any]:
        user, row = self.consume_user(code)
        return self._ent.auth._issue_session(user, user_agent or str(row.get("user_agent") or ""))
