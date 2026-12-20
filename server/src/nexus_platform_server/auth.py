# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""AuthService + FastAPI dependencies — short-lived revocable JWT, device tokens,
worker instance tokens (invariant no. 10 and the ephemeral token rule)."""

from __future__ import annotations

import datetime as _dt
import os
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Request

from .capabilities import flag_allowed
from .config import PlatformConfig
from .db import PlatformStore
from .errors import ApiProblem
from .homes import ensure_user_home
from .security import (
    PAIRED_CLIENT_KINDS,
    gen_token,
    hash_password,
    mint_jwt,
    sha256_hex,
    verify_jwt,
    verify_password,
)

_JWT_SECRET_FILE = "jwt_secret"


@dataclass
class Principal:
    """Identity authenticated on the request."""

    user_id: str
    role: str
    session_id: str | None = None  # None when authenticated by device token
    device_id: str | None = None


class LoginRateLimiter:
    """In memory, per (client IP, email) — 5 attempts / minute.

    Keyed by IP as well so a third party cannot lock a victim out by spamming
    their e-mail from elsewhere. Thread-safe (sync handlers run in a pool) and
    expired keys are purged, so memory does not grow with distinct keys.
    """

    def __init__(self, max_attempts: int = 5, window_secs: int = 60) -> None:
        self._max = max_attempts
        self._window = window_secs
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.monotonic()

    @staticmethod
    def key(client_ip: str, subject: str) -> str:
        return f"{client_ip}|{subject.strip().lower()}"

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            if now - self._last_sweep >= self._window:
                self._last_sweep = now
                for k in [
                    k for k, v in self._hits.items()
                    if not v or now - v[-1] >= self._window
                ]:
                    del self._hits[k]
            hits = [t for t in self._hits.get(key, []) if now - t < self._window]
            if len(hits) >= self._max:
                self._hits[key] = hits
                raise ApiProblem(429, "too many login attempts", code="too_many_login_attempts")
            hits.append(now)
            self._hits[key] = hits


class AuthService:
    def __init__(self, config: PlatformConfig, store: PlatformStore) -> None:
        self._config = config
        self._store = store
        self._secret = self._load_or_create_secret()
        self.rate_limiter = LoginRateLimiter()

    def _load_or_create_secret(self) -> str:
        path = Path(self._config.data_dir) / _JWT_SECRET_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
        secret = gen_token(48)
        # created 0o600 from the start (no window where it is world-readable)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:  # lost a race with another process: use theirs
            return path.read_text(encoding="utf-8").strip()
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(secret)
        return secret

    # --- contas ---------------------------------------------------------
    def create_user(
        self,
        email: str,
        password: str,
        role: str,
        plan_id: str | None,
    ) -> dict[str, Any]:
        user_id = secrets.token_hex(8)
        home = ensure_user_home(self._config, user_id, display_name=email.split("@")[0])
        self._store.create_user(
            user_id=user_id,
            email=email,
            password_hash=hash_password(password),
            role=role,
            plan_id=plan_id or self._store.default_plan_id(),
            home_path=str(home),
        )
        user = self._store.get_user(user_id)
        assert user is not None
        return user

    @property
    def jwt_secret(self) -> str:
        """Gateway secret (JWT signing + Fernet derivation) for sibling modules."""
        return self._secret

    def throttle(self, scope: str, client_ip: str) -> None:
        """Rate-limits a public auth endpoint (bootstrap/accept/reset) per client IP."""
        self.rate_limiter.check(self.rate_limiter.key(client_ip, scope))

    def issue_session(self, user: dict[str, Any], user_agent: str = "") -> dict[str, Any]:
        """Opens a session for an already-authenticated user (public wrapper)."""
        return self._issue_session(user, user_agent)

    def bootstrap_master(self, email: str, password: str) -> dict[str, Any]:
        """Creates the first account (master) — atomic: under the store write lock,
        so two concurrent bootstraps cannot both see an empty users table."""
        with self._store.write_lock:
            if self._store.count_users() > 0:
                raise ApiProblem(403, "bootstrap closed, use an invite", code="bootstrap_closed")
            return self.create_user(email=email, password=password, role="master", plan_id=None)

    def login(
        self, email: str, password: str, user_agent: str = "", client_ip: str = ""
    ) -> dict[str, Any]:
        self.rate_limiter.check(self.rate_limiter.key(client_ip, email))
        user = self._store.get_user_by_email(email)
        if not user or not verify_password(str(user["password_hash"]), password):
            raise ApiProblem(401, "invalid credentials", code="invalid_credentials")
        if user["status"] != "active":  # disabled/offboarded: no session at all (only after the password checks out)
            raise ApiProblem(403, "account is not active", code="account_inactive")
        return self._issue_session(user, user_agent)

    def reauthenticate(self, user_id: str, password: str) -> None:
        """Checks the password of someone ALREADY logged in, without opening a new session.

        Shares the attempts budget with login (same key: the e-mail), so it
        does not become a second door for brute force.
        """
        user = self._store.get_user(user_id)
        if not user or user["status"] != "active":
            raise ApiProblem(401, "unauthorized", code="unauthorized")
        self.rate_limiter.check(self.rate_limiter.key("", str(user["email"])))
        if not verify_password(str(user["password_hash"]), password):
            raise ApiProblem(401, "invalid credentials", code="invalid_credentials")

    def accept_invite(
        self, invite_token: str, password: str, user_agent: str = ""
    ) -> dict[str, Any]:

        invite = self._store.get_invite(invite_token)
        if not invite:
            raise ApiProblem(404, "invite not found", code="invite_not_found")
        if invite["used_at"]:
            raise ApiProblem(400, "invite already used", code="invite_used")
        if str(invite["expires_at"]) <= _dt.datetime.now(_dt.UTC).isoformat():
            raise ApiProblem(400, "invite expired", code="invite_expired")
        if self._store.get_user_by_email(str(invite["email"])):
            raise ApiProblem(400, "email already registered", code="email_registered")
        # single-use is decided by ONE atomic UPDATE (two concurrent accepts: one wins)
        if not self._store.consume_invite(invite_token):
            raise ApiProblem(400, "invite already used", code="invite_used")
        try:
            user = self.create_user(
                email=str(invite["email"]),
                password=password,
                role="user",
                plan_id=invite["plan_id"] or self._store.default_plan_id(),
            )
        except Exception:
            self._store.release_invite(invite_token)  # do not burn the invite on failure
            raise
        return self._issue_session(user, user_agent)

    def change_password(
        self, user_id: str, current_password: str, new_password: str,
        keep_session_id: str | None,
    ) -> int:
        """Changes the password of the logged-in user (checks the current one) and drops the OTHER
        sessions; returns how many were revoked."""
        if len(new_password) < 8:
            raise ApiProblem(422, "password too short", code="password_too_short")
        self.reauthenticate(user_id, current_password)
        self._store.set_user_password_hash(user_id, hash_password(new_password))
        return self._store.revoke_other_sessions(user_id, keep_session_id)

    def reset_password(
        self, token: str, password: str, user_agent: str = ""
    ) -> dict[str, Any]:
        """Consumes a reset token (issued by the master), changes the password, revokes
        ALL old sessions and opens a new one."""
        if len(password) < 8:
            raise ApiProblem(422, "password too short", code="password_too_short")
        token_hash = sha256_hex(token)
        reset = self._store.get_password_reset(token_hash)
        if not reset:
            raise ApiProblem(404, "reset link not found", code="reset_not_found")
        if reset["used_at"]:
            raise ApiProblem(400, "reset link already used", code="reset_used")
        if str(reset["expires_at"]) <= _dt.datetime.now(_dt.UTC).isoformat():
            raise ApiProblem(400, "reset link expired", code="reset_expired")
        user = self._store.get_user(str(reset["user_id"]))
        if not user or user["status"] != "active":
            raise ApiProblem(404, "user not found", code="user_not_found")
        if not self._store.consume_password_reset(token_hash):
            raise ApiProblem(400, "reset link already used", code="reset_used")
        self._store.set_user_password_hash(str(user["id"]), hash_password(password))
        self._store.revoke_all_sessions(str(user["id"]))
        return self._issue_session(user, user_agent)

    def _issue_session(self, user: dict[str, Any], user_agent: str) -> dict[str, Any]:

        session_id = secrets.token_hex(12)
        token, _exp = mint_jwt(
            self._secret, str(user["id"]), session_id, self._config.jwt_ttl_minutes
        )
        expires_at = (
            _dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=self._config.jwt_ttl_minutes)
        ).isoformat()
        self._store.create_session(
            session_id=session_id,
            user_id=str(user["id"]),
            token_hash=sha256_hex(token),
            expires_at=expires_at,
            user_agent=user_agent[:200],
        )
        return {
            "token": token,
            "session_id": session_id,
            "expires_at": expires_at,
            "user": {"id": user["id"], "email": user["email"], "role": user["role"]},
        }

    # --- validation -------------------------------------------------------
    def principal_from_bearer(self, request: Request) -> Principal | None:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            return None
        token = auth[7:].strip()
        if not token:
            return None
        # 1. user JWT — revocation = row in auth_sessions (no. 10)
        claims = verify_jwt(self._secret, token)
        if claims:
            session = self._store.get_active_session(str(claims.get("jti", "")))
            if not session:
                return None
            user = self._store.get_user(str(claims.get("sub", "")))
            if not user or user["status"] != "active":
                return None
            # "iOS" group permission: the app identifies itself via X-Nexus-Client.
            if request.headers.get("x-nexus-client", "").lower() == "ios" and not flag_allowed(
                self._store.get_plan(str(user.get("plan_id") or "")), "can_ios"
            ):
                raise ApiProblem(
                    403, "the iOS app is not enabled for your group — ask your admin",
                    code="feature_disabled", params={"feature": "can_ios"},
                )
            return Principal(
                user_id=str(user["id"]), role=str(user["role"]), session_id=session["id"]
            )
        # 2. device token (satellite/extension — real issuance in phase 2)
        device = self._store.get_active_device_by_token_hash(
            sha256_hex(token), exclude_kinds=PAIRED_CLIENT_KINDS
        )
        if device:
            user = self._store.get_user(str(device["user_id"]))
            if user and user["status"] == "active":
                return Principal(
                    user_id=str(user["id"]),
                    role=str(user["role"]),
                    device_id=str(device["device_id"]),
                )
        return None


def require_principal(auth: AuthService, request: Request) -> Principal:
    principal = auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def require_master(principal: Principal) -> Principal:
    if principal.role != "master":
        raise ApiProblem(403, "master only", code="master_only")
    return principal
