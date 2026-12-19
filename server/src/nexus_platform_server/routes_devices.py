# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""POST/DELETE /api/devices/push — registration of the iOS app's APNs token.

GATEWAY route (must come before the proxy's catch-all /api): the token
belongs to the authenticated user and push sending originates from the control plane,
not the worker. The `push_devices` table is created here (CREATE IF NOT EXISTS,
idempotent) to avoid touching the central schema.

The real SENDING (APNs) is an adapter disabled by default — see push_apns.py.
This route only stores who receives.
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .errors import ApiProblem

router = APIRouter(prefix="/api/devices")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS push_devices(
  token TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT 'ios',
  bundle_id TEXT NOT NULL DEFAULT '',
  environment TEXT NOT NULL DEFAULT 'production',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_push_devices_user ON push_devices(user_id);
"""

# APNs token: hex (32 bytes today; Apple warns the size may grow).
_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{32,512}$")


def ensure_schema(store: Any) -> None:
    with store.write_lock:
        store._conn.executescript(_SCHEMA)
        store._conn.commit()


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat()


class PushRegistration(BaseModel):
    token: str
    platform: str = "ios"
    bundle_id: str = Field(default="", alias="bundleId", max_length=200)
    environment: str = "production"

    model_config = {"populate_by_name": True}


class PushUnregister(BaseModel):
    token: str


def _principal(request: Request):
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def list_user_tokens(store: Any, user_id: str) -> list[dict[str, Any]]:
    """Push destinations of a user (used by the sending adapter)."""
    rows = store._conn.execute(
        "SELECT token, platform, bundle_id, environment FROM push_devices WHERE user_id=?",
        (user_id,),
    ).fetchall()
    return [dict(r) for r in rows]


@router.post("/push")
def register_push(payload: PushRegistration, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    store = request.app.state.platform.store
    token = payload.token.strip()
    if not _TOKEN_RE.match(token):
        raise ApiProblem(422, "invalid push token", code="push_token_invalid")
    if payload.platform != "ios":
        raise ApiProblem(422, "unsupported platform", code="push_platform_unsupported")
    if payload.environment not in ("sandbox", "production"):
        raise ApiProblem(422, "invalid environment", code="push_environment_invalid")
    token = token.lower()
    now = _now()
    with store.write_lock:
        # The same device switched accounts: the token now belongs to the current user.
        store._conn.execute(
            "INSERT INTO push_devices(token, user_id, platform, bundle_id, environment, "
            "created_at, updated_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(token) DO UPDATE SET user_id=excluded.user_id, "
            "platform=excluded.platform, bundle_id=excluded.bundle_id, "
            "environment=excluded.environment, updated_at=excluded.updated_at",
            (token, principal.user_id, payload.platform, payload.bundle_id,
             payload.environment, now, now),
        )
        store._conn.commit()
    sender = getattr(request.app.state.platform, "push_sender", None)
    return {"ok": True, "deliverable": bool(sender is not None and sender.enabled)}


@router.delete("/push")
def unregister_push(payload: PushUnregister, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    store = request.app.state.platform.store
    with store.write_lock:
        cur = store._conn.execute(
            "DELETE FROM push_devices WHERE token=? AND user_id=?",
            (payload.token.strip().lower(), principal.user_id),
        )
        store._conn.commit()
    return {"ok": True, "removed": cur.rowcount}
