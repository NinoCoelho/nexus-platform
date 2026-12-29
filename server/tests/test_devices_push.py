# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""POST/DELETE /api/devices/push — registration of the iOS app's APNs token.

Hermetic: real app (create_app) with temporary data, no worker
(create_app does not start anything until the lifespan, and TestClient without `with` does not run it).
Covers: mandatory auth, token validation, idempotent upsert, two accounts on
the same device, the table migration, isolation on DELETE and disabled sending adapter.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.push_apns import NullPushSender
from nexus_platform_server.routes_devices import (
    ensure_schema,
    forget_token,
    list_user_tokens,
    list_watches,
)

TOKEN = "ab" * 32


def _client(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform"))
    platform = app.state.platform
    a = platform.auth.create_user("a@x.com", "pw123456", role="user", plan_id=None)
    b = platform.auth.create_user("b@x.com", "pw123456", role="user", plan_id=None)
    ta = platform.auth.login("a@x.com", "pw123456")["token"]
    tb = platform.auth.login("b@x.com", "pw123456")["token"]
    return TestClient(app), platform, a, b, {"Authorization": f"Bearer {ta}"}, {"Authorization": f"Bearer {tb}"}


def test_requires_auth(tmp_path: Path) -> None:
    client, *_ = _client(tmp_path)
    assert client.post("/api/devices/push", json={"token": TOKEN}).status_code == 401


def test_register_is_idempotent_and_not_deliverable_by_default(tmp_path: Path) -> None:
    client, platform, a, _b, ha, _hb = _client(tmp_path)
    body = {"token": TOKEN.upper(), "bundleId": "br.com.opex.nexus-platform", "environment": "sandbox"}
    for _ in range(2):
        r = client.post("/api/devices/push", json=body, headers=ha)
        assert r.status_code == 200
        assert r.json() == {"ok": True, "deliverable": False}
    rows = list_user_tokens(platform.store, str(a["id"]))
    assert len(rows) == 1
    assert rows[0]["token"] == TOKEN  # normalized to lowercase
    assert rows[0]["environment"] == "sandbox"
    assert isinstance(platform.push_sender, NullPushSender) and not platform.push_sender.enabled


def test_rejects_bad_token_and_environment(tmp_path: Path) -> None:
    client, _p, _a, _b, ha, _hb = _client(tmp_path)
    assert client.post("/api/devices/push", json={"token": "xyz"}, headers=ha).status_code == 422
    assert client.post(
        "/api/devices/push", json={"token": TOKEN, "environment": "prod"}, headers=ha
    ).status_code == 422
    assert client.post(
        "/api/devices/push", json={"token": TOKEN, "platform": "android"}, headers=ha
    ).status_code == 422


def test_two_accounts_share_a_phone_and_delete_is_scoped(tmp_path: Path) -> None:
    client, platform, a, b, ha, hb = _client(tmp_path)
    for headers, ref in ((ha, "ref-a"), (hb, "ref-b")):
        body = {"token": TOKEN, "serverRef": ref}
        assert client.post("/api/devices/push", json=body, headers=headers).status_code == 200
    assert [r["server_ref"] for r in list_user_tokens(platform.store, str(a["id"]))] == ["ref-a"]
    assert [r["server_ref"] for r in list_user_tokens(platform.store, str(b["id"]))] == ["ref-b"]
    # signing out of B leaves A registered
    r = client.request("DELETE", "/api/devices/push", json={"token": TOKEN}, headers=hb)
    assert r.json()["removed"] == 1
    assert len(list_user_tokens(platform.store, str(a["id"]))) == 1
    forget_token(platform.store, TOKEN)
    assert list_user_tokens(platform.store, str(a["id"])) == []


def test_old_table_keyed_by_token_is_migrated(tmp_path: Path) -> None:
    store = PlatformStore(tmp_path / "platform.db")
    with store.write_lock:
        store._conn.executescript(
            "DROP TABLE IF EXISTS push_devices;"
            "CREATE TABLE push_devices(token TEXT PRIMARY KEY, user_id TEXT NOT NULL,"
            " platform TEXT NOT NULL DEFAULT 'ios', bundle_id TEXT NOT NULL DEFAULT '',"
            " environment TEXT NOT NULL DEFAULT 'production', created_at TEXT NOT NULL,"
            " updated_at TEXT NOT NULL);"
            f"INSERT INTO push_devices VALUES('{TOKEN}','u1','ios','','sandbox','2026','2026');"
        )
        store._conn.commit()
    ensure_schema(store)
    ensure_schema(store)  # idempotent
    with store.write_lock:
        store._conn.execute(
            "INSERT INTO push_devices(token, user_id, created_at, updated_at) VALUES(?,?,?,?)",
            (TOKEN, "u2", "2026", "2026"),
        )
        store._conn.commit()
    assert [r["environment"] for r in list_user_tokens(store, "u1")] == ["sandbox"]
    assert len(list_user_tokens(store, "u2")) == 1

def test_watch_turn_and_internal_events_auth(tmp_path: Path) -> None:
    client, platform, a, _b, ha, _hb = _client(tmp_path)
    body = {"sessionId": "s1", "serverRef": "ref", "activityToken": TOKEN, "environment": "sandbox"}
    assert client.put("/api/devices/push/watch", json=body).status_code == 401
    assert client.put("/api/devices/push/watch", json=body, headers=ha).status_code == 200
    # Re-watching without a token keeps the activity's token.
    again = {"sessionId": "s1", "serverRef": "ref"}
    assert client.put("/api/devices/push/watch", json=again, headers=ha).status_code == 200
    assert list_watches(platform.store, str(a["id"]), "s1")[0]["activity_token"] == TOKEN
    event = {"kind": "finished", "session_id": "s1"}
    assert client.post("/internal/push/events", json=event).status_code == 401
    assert client.post("/internal/push/events", json=event, headers=ha).status_code == 401
