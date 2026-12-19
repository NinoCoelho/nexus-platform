# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""POST/DELETE /api/devices/push — registration of the iOS app's APNs token.

Hermetic: real app (create_app) with temporary data, no worker
(create_app does not start anything until the lifespan, and TestClient without `with` does not run it).
Covers: mandatory auth, token validation, idempotent upsert, account switch on
the same device, isolation on DELETE and disabled sending adapter.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from conftest import make_config
from nexus_platform_server.app import create_app
from nexus_platform_server.push_apns import NullPushSender
from nexus_platform_server.routes_devices import list_user_tokens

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


def test_token_moves_to_new_account_and_delete_is_scoped(tmp_path: Path) -> None:
    client, platform, a, b, ha, hb = _client(tmp_path)
    assert client.post("/api/devices/push", json={"token": TOKEN}, headers=ha).status_code == 200
    # the same device logs in with another account
    assert client.post("/api/devices/push", json={"token": TOKEN}, headers=hb).status_code == 200
    assert list_user_tokens(platform.store, str(a["id"])) == []
    assert len(list_user_tokens(platform.store, str(b["id"]))) == 1
    # A cannot delete B's registration
    r = client.request("DELETE", "/api/devices/push", json={"token": TOKEN}, headers=ha)
    assert r.json()["removed"] == 0
    r = client.request("DELETE", "/api/devices/push", json={"token": TOKEN}, headers=hb)
    assert r.json()["removed"] == 1
