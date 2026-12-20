"""/admin/settings (voice/search/agent): master-only, validation, round-trip."""

from __future__ import annotations

import httpx
import pytest

from conftest import make_config
from nexus_platform_server.app import create_app

PW = "pw123456"


@pytest.fixture
def app(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spa</html>")
    monkeypatch.setenv("NEXUS_PLATFORM_WEB_DIST", str(dist))
    app = create_app(make_config(tmp_path / "platform"))
    p = app.state.platform
    p.auth.create_user("m@x.com", PW, role="master", plan_id=None)
    p.auth.create_user("u@x.com", PW, role="user", plan_id=None)
    return app


@pytest.fixture
def c(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _hdr(app, email):
    tok = app.state.platform.auth.login(email, PW, user_agent="pytest")["token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.mark.parametrize("kind", ["voice", "search", "agent"])
async def test_requires_auth_and_master(c, app, kind):
    url = f"/admin/settings/{kind}"
    assert (await c.get(url)).status_code == 401
    assert (await c.put(url, json={})).status_code == 401
    user = _hdr(app, "u@x.com")
    assert (await c.get(url, headers=user)).status_code == 403
    assert (await c.put(url, json={}, headers=user)).status_code == 403


@pytest.mark.parametrize("kind", ["voice", "search", "agent"])
async def test_defaults_to_empty(c, app, kind):
    r = await c.get(f"/admin/settings/{kind}", headers=_hdr(app, "m@x.com"))
    assert r.status_code == 200 and r.json() == {}


async def test_non_master_put_does_not_persist(c, app):
    await c.put("/admin/settings/agent", json={"max_iterations": 5}, headers=_hdr(app, "u@x.com"))
    assert (await c.get("/admin/settings/agent", headers=_hdr(app, "m@x.com"))).json() == {}


async def test_agent_limits_roundtrip_drops_unset(c, app):
    m = _hdr(app, "m@x.com")
    r = await c.put("/admin/settings/agent", json={"max_iterations": 30, "prompt_cache": False}, headers=m)
    assert r.json() == {"max_iterations": 30, "prompt_cache": False}
    assert (await c.get("/admin/settings/agent", headers=m)).json() == {"max_iterations": 30, "prompt_cache": False}
    # PUT replaces the whole value
    await c.put("/admin/settings/agent", json={"card_max_retries": 2}, headers=m)
    assert (await c.get("/admin/settings/agent", headers=m)).json() == {"card_max_retries": 2}


@pytest.mark.parametrize("body", [
    {"max_iterations": 0}, {"max_iterations": 201}, {"auto_compact_threshold_pct": 19},
    {"empty_retry_max": 6}, {"unknown_key": 1}, {"max_iterations": "many"},
])
async def test_agent_limits_validation(c, app, body):
    m = _hdr(app, "m@x.com")
    assert (await c.put("/admin/settings/agent", json=body, headers=m)).status_code == 422
    assert (await c.get("/admin/settings/agent", headers=m)).json() == {}


async def test_voice_roundtrip_and_empty_sections_dropped(c, app):
    m = _hdr(app, "m@x.com")
    body = {"transcription": {"mode": "remote", "remote": {"base_url": "https://stt.example", "model": "w"}},
            "tts": {}}
    r = await c.put("/admin/settings/voice", json=body, headers=m)
    assert r.json() == {"transcription": {"mode": "remote", "remote": {"base_url": "https://stt.example", "model": "w"}}}
    assert (await c.get("/admin/settings/voice", headers=m)).json() == r.json()


@pytest.mark.parametrize("body", [
    {"transcription": {"mode": "cloud"}}, {"transcription": {"device": "tpu"}},
    {"tts": {"enabled": "maybe"}}, {"other": 1}, {"transcription": {"remote": {"x": 1}}},
])
async def test_voice_validation(c, app, body):
    assert (await c.put("/admin/settings/voice", json=body, headers=_hdr(app, "m@x.com"))).status_code == 422


async def test_search_providers_validation_and_roundtrip(c, app):
    m = _hdr(app, "m@x.com")
    ok = await c.put("/admin/settings/search",
                     json={"enabled": True, "providers": [{"type": "brave", "key_env": "BRAVE_KEY"}]}, headers=m)
    assert ok.status_code == 200
    assert ok.json()["providers"] == [{"type": "brave", "key_env": "BRAVE_KEY", "timeout": 10.0}]
    for bad in ({"providers": [{"type": ""}]}, {"providers": [{"type": "x", "timeout": 0}]},
                {"providers": [{"type": "x", "timeout": 500}]}):
        assert (await c.put("/admin/settings/search", json=bad, headers=m)).status_code == 422
    assert (await c.get("/admin/settings/search", headers=m)).json()["enabled"] is True
