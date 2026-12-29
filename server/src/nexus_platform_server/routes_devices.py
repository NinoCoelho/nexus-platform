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

# One row per phone AND account: two accounts on one phone both get their pushes.
_DEVICES = """
CREATE TABLE IF NOT EXISTS push_devices(
  token TEXT NOT NULL,
  user_id TEXT NOT NULL,
  platform TEXT NOT NULL DEFAULT 'ios',
  bundle_id TEXT NOT NULL DEFAULT '',
  environment TEXT NOT NULL DEFAULT 'production',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  server_ref TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (token, user_id)
);
"""

_SCHEMA = _DEVICES + """
CREATE INDEX IF NOT EXISTS idx_push_devices_user ON push_devices(user_id);
CREATE TABLE IF NOT EXISTS push_watches(
  user_id TEXT NOT NULL,
  server_ref TEXT NOT NULL,
  session_id TEXT NOT NULL,
  activity_token TEXT NOT NULL DEFAULT '',
  environment TEXT NOT NULL DEFAULT 'production',
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_id, server_ref, session_id)
);
"""

# A watch whose turn never reported "finished" (worker restart) expires.
_WATCH_TTL = _dt.timedelta(hours=24)

# APNs token: hex (32 bytes today; Apple warns the size may grow).
_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{32,512}$")


def ensure_schema(store: Any) -> None:
    with store.write_lock:
        store._conn.executescript(_SCHEMA)
        # column name -> position in the primary key (0 = not part of it)
        columns = {r[1]: r[5] for r in store._conn.execute("PRAGMA table_info(push_devices)")}
        if "server_ref" not in columns:
            store._conn.execute(
                "ALTER TABLE push_devices ADD COLUMN server_ref TEXT NOT NULL DEFAULT ''"
            )
        if not columns["user_id"]:
            # Older tables were keyed by the token alone.
            names = (
                "token, user_id, platform, bundle_id, environment, "
                "created_at, updated_at, server_ref"
            )
            store._conn.executescript(
                "BEGIN; ALTER TABLE push_devices RENAME TO push_devices_old;"
                + _DEVICES
                + f"INSERT INTO push_devices({names}) SELECT {names} FROM push_devices_old;"
                "DROP TABLE push_devices_old;"
                "CREATE INDEX idx_push_devices_user ON push_devices(user_id); COMMIT;"
            )
        store._conn.commit()


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat()


class PushRegistration(BaseModel):
    token: str
    platform: str = "ios"
    bundle_id: str = Field(default="", alias="bundleId", max_length=200)
    environment: str = "production"
    # Opaque id the app gives this account; echoed in pushes so a tap opens the right one.
    server_ref: str = Field(default="", alias="serverRef", max_length=64)

    model_config = {"populate_by_name": True}


class PushWatch(BaseModel):
    session_id: str = Field(alias="sessionId", min_length=1, max_length=200)
    server_ref: str = Field(alias="serverRef", min_length=1, max_length=64)
    activity_token: str = Field(default="", alias="activityToken")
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
        "SELECT token, platform, bundle_id, environment, server_ref "
        "FROM push_devices WHERE user_id=?",
        (user_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_watches(store: Any, user_id: str, session_id: str) -> list[dict[str, Any]]:
    limit = (_dt.datetime.now(_dt.UTC) - _WATCH_TTL).isoformat()
    rows = store._conn.execute(
        "SELECT server_ref, activity_token, environment FROM push_watches "
        "WHERE user_id=? AND session_id=? AND updated_at>=?",
        (user_id, session_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def drop_watch(store: Any, user_id: str, session_id: str) -> None:
    with store.write_lock:
        store._conn.execute(
            "DELETE FROM push_watches WHERE user_id=? AND session_id=?", (user_id, session_id)
        )
        store._conn.commit()


def forget_token(store: Any, token: str) -> None:
    """APNs said this token is dead."""
    with store.write_lock:
        store._conn.execute("DELETE FROM push_devices WHERE token=?", (token,))
        store._conn.execute(
            "UPDATE push_watches SET activity_token='' WHERE activity_token=?", (token,)
        )
        store._conn.commit()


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
        store._conn.execute(
            "INSERT INTO push_devices(token, user_id, platform, bundle_id, environment, "
            "created_at, updated_at, server_ref) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(token, user_id) DO UPDATE SET "
            "platform=excluded.platform, bundle_id=excluded.bundle_id, "
            "environment=excluded.environment, updated_at=excluded.updated_at, "
            "server_ref=excluded.server_ref",
            (token, principal.user_id, payload.platform, payload.bundle_id,
             payload.environment, now, now, payload.server_ref),
        )
        store._conn.commit()
    sender = getattr(request.app.state.platform, "push_sender", None)
    return {"ok": True, "deliverable": bool(sender is not None and sender.enabled)}


@router.delete("/push")
def unregister_push(payload: PushUnregister, request: Request) -> dict[str, Any]:
    principal = _principal(request)
    store = request.app.state.platform.store
    with store.write_lock:
        store._conn.execute(
            "DELETE FROM push_watches WHERE user_id=? AND server_ref IN "
            "(SELECT server_ref FROM push_devices WHERE token=? AND user_id=?)",
            (principal.user_id, payload.token.strip().lower(), principal.user_id),
        )
        cur = store._conn.execute(
            "DELETE FROM push_devices WHERE token=? AND user_id=?",
            (payload.token.strip().lower(), principal.user_id),
        )
        store._conn.commit()
    return {"ok": True, "removed": cur.rowcount}


@router.put("/push/watch")
def watch_turn(payload: PushWatch, request: Request) -> dict[str, Any]:
    """The phone wants Live Activity updates and the "finished" alert for a turn."""
    principal = _principal(request)
    store = request.app.state.platform.store
    token = payload.activity_token.strip().lower()
    if token and not _TOKEN_RE.match(token):
        raise ApiProblem(422, "invalid push token", code="push_token_invalid")
    if payload.environment not in ("sandbox", "production"):
        raise ApiProblem(422, "invalid environment", code="push_environment_invalid")
    with store.write_lock:
        # An empty token never erases one already registered for this activity.
        store._conn.execute(
            "INSERT INTO push_watches(user_id, server_ref, session_id, activity_token, "
            "environment, updated_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(user_id, server_ref, session_id) DO UPDATE SET "
            "activity_token=CASE WHEN excluded.activity_token='' THEN activity_token "
            "ELSE excluded.activity_token END, "
            "environment=excluded.environment, updated_at=excluded.updated_at",
            (principal.user_id, payload.server_ref, payload.session_id, token,
             payload.environment, _now()),
        )
        store._conn.commit()
    sender = getattr(request.app.state.platform, "push_sender", None)
    return {"ok": True, "deliverable": bool(sender is not None and sender.enabled)}
