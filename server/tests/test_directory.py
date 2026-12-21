# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/directory/groups|users: minimal directory for the Publish dialog."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from conftest import make_config
from nexus_platform_server import routes_directory as rdir
from nexus_platform_server.app import create_app


@pytest.fixture(autouse=True)
def _reset_rate():
    rdir._hits.clear()
    yield


@pytest.fixture
def app(tmp_path: Path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>spa</html>")
    monkeypatch.setenv("NEXUS_PLATFORM_WEB_DIST", str(dist))
    app = create_app(make_config(tmp_path / "platform"))
    p = app.state.platform
    p.store.create_plan("dash", "Dash", None, 25, 0, 20, "pool", json.dumps({"can_dashboards": True}))
    p.store.create_plan("nodash", "Sem", None, 25, 0, 20, "pool", "{}")
    p.auth.create_user("a@x.com", "pw123456", role="user", plan_id="dash")
    p.auth.create_user("alice@x.com", "pw123456", role="user", plan_id="dash")
    p.auth.create_user("bob@x.com", "pw123456", role="user", plan_id="nodash")
    p.auth.create_user("m@x.com", "pw123456", role="master", plan_id=None)
    gone = p.auth.create_user("gone@x.com", "pw123456", role="user", plan_id="dash")
    p.store._conn.execute("UPDATE users SET status='disabled' WHERE id=?", (gone["id"],))
    p.store._conn.commit()
    return app


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _login(app, email: str) -> dict:
    tok = app.state.platform.auth.login(email, "pw123456", user_agent="pytest")["token"]
    return {"Authorization": f"Bearer {tok}"}


async def test_requires_login(app) -> None:
    async with _client(app) as c:
        assert (await c.get("/directory/groups")).status_code == 401
        assert (await c.get("/directory/users?q=al")).status_code == 401


async def test_flag_required(app) -> None:
    async with _client(app) as c:
        for path in ("/directory/groups", "/directory/users?q=al"):
            r = await c.get(path, headers=_login(app, "bob@x.com"))
            assert r.status_code == 403
            assert r.json()["code"] == "feature_disabled"


async def test_groups_minimal_fields_and_filter(app) -> None:
    async with _client(app) as c:
        h = _login(app, "alice@x.com")
        r = await c.get("/directory/groups", headers=h)
        assert r.status_code == 200
        groups = r.json()["groups"]
        assert {g["id"] for g in groups} >= {"dash", "nodash"}
        assert all(set(g) == {"id", "name"} for g in groups)
        r = await c.get("/directory/groups?q=SEM", headers=h)
        assert [g["id"] for g in r.json()["groups"]] == ["nodash"]


async def test_users_minimal_fields_no_leak_and_inactive_hidden(app) -> None:
    async with _client(app) as c:
        r = await c.get("/directory/users?q=@x.com", headers=_login(app, "alice@x.com"))
        assert r.status_code == 200
        users = r.json()["users"]
        emails = [u["email"] for u in users]
        assert emails == sorted(emails)
        assert "gone@x.com" not in emails and "alice@x.com" in emails
        assert all(set(u) == {"id", "display_name", "email"} for u in users)
        body = r.text.lower()
        for bad in ("role", "plan_id", "password", "token", "status"):
            assert bad not in body


async def test_users_filter_min_chars_and_limit(app) -> None:
    async with _client(app) as c:
        h = _login(app, "alice@x.com")
        assert (await c.get("/directory/users", headers=h)).status_code == 422
        assert (await c.get("/directory/users?q=a", headers=h)).status_code == 422
        r = await c.get("/directory/users?q=ALICE", headers=h)
        assert [u["email"] for u in r.json()["users"]] == ["alice@x.com"]
        r = await c.get("/directory/users?q=@x.com&limit=2", headers=h)
        assert len(r.json()["users"]) == 2
        r = await c.get("/directory/groups?limit=1", headers=h)
        assert len(r.json()["groups"]) == 1


async def test_master_allowed_and_rate_limit(app, monkeypatch) -> None:
    async with _client(app) as c:
        h = _login(app, "m@x.com")
        assert (await c.get("/directory/groups", headers=h)).status_code == 200
        monkeypatch.setattr(rdir, "_RATE_MAX", 2)
        rdir._hits.clear()
        codes = [(await c.get("/directory/groups", headers=h)).status_code for _ in range(3)]
        assert codes == [200, 200, 429]


async def test_collab_directory_needs_login_but_not_the_dashboards_flag(app) -> None:
    async with _client(app) as c:
        assert (await c.get("/directory/collab/groups")).status_code == 401
        bob = _login(app, "bob@x.com")  # group without can_dashboards
        assert (await c.get("/directory/groups", headers=bob)).status_code == 403
        groups = await c.get("/directory/collab/groups", headers=bob)
        assert groups.status_code == 200 and {g["id"] for g in groups.json()["groups"]} >= {"dash", "nodash"}
        users = (await c.get("/directory/collab/users?q=alic", headers=bob)).json()["users"]
        assert [u["email"] for u in users] == ["alice@x.com"]
        # same anti-enumeration rule as the dashboards directory: short prefixes return nothing for non-masters
        assert (await c.get("/directory/collab/users?q=al", headers=bob)).json() == {"users": []}
