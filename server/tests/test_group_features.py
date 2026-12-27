# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Group permissions "Features" (voice, YOLO, extension, iOS) + admin global voice."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from conftest import make_config
from nexus_platform_server import routes_extension as rx
from nexus_platform_server.app import create_app
from nexus_platform_server.capabilities import feature_snapshot, flag_allowed


def _plan(flags: dict | None) -> dict:
    return {"id": "p", "flags_json": json.dumps(flags or {})}


def test_defaults_open_except_yolo() -> None:
    snap = feature_snapshot(_plan({}))
    assert snap == {
        "can_voice": True,
        "can_extension": True,
        "can_ios": True,
        "can_yolo_session": False,
        "can_yolo_jobs": False,
        "can_workflows": False,
        "can_desktop": False,
        "can_dashboards": False,
        "can_personal_mcp": False,
        "can_m365": False,
        "can_google": False,
    }
    assert feature_snapshot(None)["can_desktop"] is False
    assert feature_snapshot(None)["can_yolo_session"] is False
    assert feature_snapshot(None)["can_workflows"] is False


def test_explicit_flags_win() -> None:
    plan = _plan({"can_voice": False, "can_yolo_jobs": True})
    assert flag_allowed(plan, "can_voice") is False
    assert flag_allowed(plan, "can_yolo_jobs") is True
    assert flag_allowed(plan, "can_ios") is True


@pytest.fixture(autouse=True)
def _reset_rate():
    rx._attempts.clear()
    rx._global_attempts.clear()
    rx._reauth.clear()
    yield


@pytest.fixture
def app(tmp_path: Path):
    app = create_app(make_config(tmp_path / "platform", bridge_tools=["page"]))
    p = app.state.platform
    p.store.create_plan("restricted", "Restrito", None, 25, 0, 20, "pool",
                        json.dumps({"can_extension": False, "can_ios": False}))
    p.auth.create_user("a@x.com", "pw123456", role="master", plan_id=None)
    p.auth.create_user("b@x.com", "pw123456", role="user", plan_id="restricted")
    return app


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _tok(app, email: str) -> str:
    return app.state.platform.auth.login(email, "pw123456", user_agent="pytest")["token"]


def _h(tok: str, **extra: str) -> dict:
    return {"Authorization": f"Bearer {tok}", **extra}


async def test_extension_blocked_by_group(app) -> None:
    async with _client(app) as c:
        r = await c.get("/ext/ping", headers=_h(_tok(app, "b@x.com")))
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "feature_disabled" if "error" in r.json() else True
        ok = await c.get("/ext/ping", headers=_h(_tok(app, "a@x.com")))
        assert ok.status_code == 200


async def test_ios_client_blocked_by_group(app) -> None:
    async with _client(app) as c:
        tok = _tok(app, "b@x.com")
        blocked = await c.get("/auth/me", headers=_h(tok, **{"X-Nexus-Client": "ios"}))
        assert blocked.status_code == 403
        web = await c.get("/auth/me", headers=_h(tok))
        assert web.status_code == 200


async def test_global_voice_is_master_only_and_reaches_worker_state(app) -> None:
    body = {"transcription": {"mode": "remote", "remote": {"base_url": "http://stt"}},
            "tts": {"enabled": False}}
    async with _client(app) as c:
        denied = await c.put("/admin/settings/voice", json=body,
                             headers=_h(_tok(app, "b@x.com")))
        assert denied.status_code == 403
        ok = await c.put("/admin/settings/voice", json=body, headers=_h(_tok(app, "a@x.com")))
        assert ok.status_code == 200
        got = await c.get("/admin/settings/voice", headers=_h(_tok(app, "a@x.com")))
        assert got.json()["transcription"]["remote"] == {"base_url": "http://stt"}
    from nexus_platform_server.spawn_env import host_state

    p = app.state.platform
    state = host_state(p.store, p.store.get_user_by_email("b@x.com")
                       if hasattr(p.store, "get_user_by_email") else p.store.list_users()[1])
    assert state["global"]["voice"]["tts"] == {"enabled": False}
    assert state["features"]["can_extension"] is False


async def test_global_search_and_agent_limits(app) -> None:
    async with _client(app) as c:
        h = _h(_tok(app, "a@x.com"))
        bad = await c.put("/admin/settings/agent", json={"max_iterations": 9999}, headers=h)
        assert bad.status_code == 422
        ok = await c.put("/admin/settings/agent", json={"max_iterations": 12}, headers=h)
        assert ok.status_code == 200
        s = await c.put("/admin/settings/search",
                        json={"enabled": False, "providers": [{"type": "ddgs"}]}, headers=h)
        assert s.status_code == 200
        denied = await c.put("/admin/settings/agent", json={"max_iterations": 3},
                             headers=_h(_tok(app, "b@x.com")))
        assert denied.status_code == 403
    from nexus_platform_server.spawn_env import host_state

    p = app.state.platform
    state = host_state(p.store, p.store.list_users()[0])
    assert state["global"]["agent"] == {"max_iterations": 12}
    assert state["global"]["search"]["enabled"] is False
