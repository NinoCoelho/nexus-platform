# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Route-level contract of ``/admin/terminal/*`` and ``/api/terminal/*`` (routes_terminal.py).

Hermetic: the Docker sandbox is replaced by a fake (no process, no Docker); the audit
rows are inserted straight into the store. ``test_e2e_real_satellite.py`` only covers
the satellite ``terminal`` tool, not these routes, and nothing else referenced them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from enterprise_fakes import bootstrap_master, client, make_app, make_user

ADMIN_ROUTES = [
    ("GET", "/admin/terminal/audit"),
    ("GET", "/admin/terminal/status"),
]
USER_ROUTES = [
    ("GET", "/api/terminal/workspace"),
    ("POST", "/api/terminal/workspace/clear"),
]


class FakeSandbox:
    image = "fake/image:1"

    def __init__(self, available: bool = True) -> None:
        self._available = available
        self.removed: list[str] = []

    async def available(self) -> bool:
        return self._available

    async def remove(self, user_id: str) -> None:
        self.removed.append(user_id)


def _plan(app: Any, plan_id: str, flags: dict[str, Any]) -> None:
    app.state.platform.store.create_plan(
        plan_id, plan_id, None, 100.0, 0, 0.0, "none", flags_json=json.dumps(flags)
    )


def _workspace(app: Any, token_email: str) -> Path:
    store = app.state.platform.store
    user = next(u for u in store.list_users() if u["email"] == token_email)
    return Path(user["home_path"]) / "terminal-workspace"


def _user_id(app: Any, email: str) -> str:
    return next(u["id"] for u in app.state.platform.store.list_users() if u["email"] == email)


def _audit(app: Any, user_id: str, command: str = "echo hi", op_id: str = "op1") -> None:
    app.state.platform.store.insert_terminal_audit(
        user_id=user_id, op_id=op_id, command=command, cwd="/workspace", exit_code=0,
        status="ok", duration_ms=5, out_bytes=3, container="c1",
    )


async def _world(tmp_path: Path, sandbox: FakeSandbox | None = None):
    app = make_app(tmp_path)
    app.state.platform.terminal_sandbox = sandbox
    master = await bootstrap_master(app)
    _plan(app, "plan-term", {"can_server_terminal": True, "terminal_cpu": 2})
    alice = await make_user(app, master, "alice@corp.com", "plan-term")
    bob = await make_user(app, master, "bob@corp.com")
    return app, master, alice, bob


# --- authentication / authorization ---------------------------------------
@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES + USER_ROUTES)
async def test_unauthenticated_is_401_with_stable_shape(tmp_path: Path, method: str, path: str) -> None:
    app, *_ = await _world(tmp_path, FakeSandbox())
    async with client(app) as c:
        r = await c.request(method, path)
    assert r.status_code == 401
    assert r.json() == {"detail": "unauthorized", "code": "unauthorized", "params": {}}


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES + USER_ROUTES)
async def test_garbage_and_empty_bearer_is_401(tmp_path: Path, method: str, path: str) -> None:
    app, *_ = await _world(tmp_path, FakeSandbox())
    for header in ("Bearer not-a-jwt", "Bearer ", "Basic abc"):
        async with client(app) as c:
            r = await c.request(method, path, headers={"Authorization": header})
        assert r.status_code == 401, header
        assert r.json()["code"] == "unauthorized"


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
async def test_admin_routes_refuse_non_master(tmp_path: Path, method: str, path: str) -> None:
    app, _, alice, _ = await _world(tmp_path, FakeSandbox())
    async with client(app, alice) as c:
        r = await c.request(method, path)
    assert r.status_code == 403
    assert r.json() == {"detail": "master only", "code": "master_only", "params": {}}


async def test_revoked_session_is_401_on_user_routes(tmp_path: Path) -> None:
    app, master, alice, _ = await _world(tmp_path, FakeSandbox())
    async with client(app, alice) as c:
        assert (await c.get("/api/terminal/workspace")).status_code == 200
        out = await c.post("/auth/logout")
        assert out.status_code < 300
        r = await c.get("/api/terminal/workspace")
    assert r.status_code == 401


# --- /admin/terminal/audit -------------------------------------------------
async def test_audit_lists_newest_first_and_filters_by_user(tmp_path: Path) -> None:
    app, master, _, _ = await _world(tmp_path, FakeSandbox())
    a, b = _user_id(app, "alice@corp.com"), _user_id(app, "bob@corp.com")
    _audit(app, a, "first", "o1")
    _audit(app, b, "second", "o2")
    _audit(app, a, "third", "o3")
    async with client(app, master) as m:
        allr = (await m.get("/admin/terminal/audit")).json()
        only_a = (await m.get("/admin/terminal/audit", params={"user_id": a})).json()
        nobody = (await m.get("/admin/terminal/audit", params={"user_id": "ghost"})).json()
    assert [i["command"] for i in allr["items"]] == ["third", "second", "first"]
    assert [i["command"] for i in only_a["items"]] == ["third", "first"]
    assert {i["user_id"] for i in only_a["items"]} == {a}
    assert nobody == {"items": []}
    assert set(allr["items"][0]) >= {"ts", "user_id", "op_id", "destination", "command", "cwd",
                                     "exit_code", "status", "duration_ms", "out_bytes", "container"}


async def test_audit_limit_is_clamped_and_validated(tmp_path: Path) -> None:
    app, master, _, _ = await _world(tmp_path, FakeSandbox())
    a = _user_id(app, "alice@corp.com")
    for i in range(3):
        _audit(app, a, f"c{i}", f"o{i}")
    async with client(app, master) as m:
        assert len((await m.get("/admin/terminal/audit", params={"limit": 2})).json()["items"]) == 2
        # limit <= 0 is clamped up to 1, never an empty/unbounded dump
        assert len((await m.get("/admin/terminal/audit", params={"limit": 0})).json()["items"]) == 1
        assert len((await m.get("/admin/terminal/audit", params={"limit": -5})).json()["items"]) == 1
        assert (await m.get("/admin/terminal/audit", params={"limit": "abc"})).status_code == 422


async def test_audit_limit_is_capped_at_500(tmp_path: Path) -> None:
    app, master, _, _ = await _world(tmp_path, FakeSandbox())
    a = _user_id(app, "alice@corp.com")
    store = app.state.platform.store
    for i in range(505):
        store.insert_terminal_audit(
            user_id=a, op_id=f"o{i}", command="x", cwd="/w", exit_code=0, status="ok",
            duration_ms=1, out_bytes=0, container="c",
        )
    async with client(app, master) as m:
        items = (await m.get("/admin/terminal/audit", params={"limit": 100000})).json()["items"]
    assert len(items) == 500


async def test_audit_user_id_is_a_bound_parameter(tmp_path: Path) -> None:
    app, master, _, _ = await _world(tmp_path, FakeSandbox())
    _audit(app, _user_id(app, "alice@corp.com"))
    async with client(app, master) as m:
        r = await m.get("/admin/terminal/audit", params={"user_id": "x' OR '1'='1"})
    assert r.status_code == 200
    assert r.json() == {"items": []}


# --- /admin/terminal/status ------------------------------------------------
async def test_status_without_sandbox_reports_disabled(tmp_path: Path) -> None:
    app, master, _, _ = await _world(tmp_path, None)
    async with client(app, master) as m:
        r = await m.get("/admin/terminal/status")
    assert r.status_code == 200
    assert r.json() == {
        "enabled": False, "available": False, "image": app.state.platform.config.terminal_image,
    }


@pytest.mark.parametrize("avail", [True, False])
async def test_status_with_sandbox_reports_availability_and_image(tmp_path: Path, avail: bool) -> None:
    app, master, _, _ = await _world(tmp_path, FakeSandbox(available=avail))
    async with client(app, master) as m:
        r = await m.get("/admin/terminal/status")
    assert r.json() == {"enabled": True, "available": avail, "image": "fake/image:1"}


# --- /api/terminal/workspace ----------------------------------------------
async def test_workspace_usage_for_enabled_group(tmp_path: Path) -> None:
    app, _, alice, _ = await _world(tmp_path, FakeSandbox())
    ws = _workspace(app, "alice@corp.com")
    (ws / "sub").mkdir(parents=True)
    (ws / "sub" / "big.bin").write_bytes(b"x" * (3 * 1024 * 1024))
    async with client(app, alice) as c:
        r = await c.get("/api/terminal/workspace")
    body = r.json()
    assert r.status_code == 200
    assert body["enabled"] is True
    assert body["used_mb"] == 3.0
    assert body["quota_mb"] > 0
    assert set(body) == {"enabled", "used_mb", "quota_mb"}  # no path / container leak


async def test_workspace_usage_missing_dir_is_zero(tmp_path: Path) -> None:
    app, _, alice, _ = await _world(tmp_path, FakeSandbox())
    assert not _workspace(app, "alice@corp.com").exists()
    async with client(app, alice) as c:
        r = await c.get("/api/terminal/workspace")
    assert r.status_code == 200
    assert r.json()["used_mb"] == 0
    assert r.json()["enabled"] is True


async def test_workspace_usage_for_group_without_terminal_flag(tmp_path: Path) -> None:
    app, _, _, bob = await _world(tmp_path, FakeSandbox())
    async with client(app, bob) as c:
        r = await c.get("/api/terminal/workspace")
    assert r.status_code == 200
    assert r.json() == {"enabled": False, "used_mb": 0, "quota_mb": 0}


async def test_workspace_flag_must_be_literally_true(tmp_path: Path) -> None:
    app, master, _, _ = await _world(tmp_path, FakeSandbox())
    _plan(app, "plan-str", {"can_server_terminal": "true"})
    tok = await make_user(app, master, "carol@corp.com", "plan-str")
    async with client(app, tok) as c:
        assert (await c.get("/api/terminal/workspace")).json()["enabled"] is False


async def test_workspace_usage_is_per_caller(tmp_path: Path) -> None:
    app, _, alice, bob = await _world(tmp_path, FakeSandbox())
    ws = _workspace(app, "alice@corp.com")
    ws.mkdir(parents=True)
    (ws / "f").write_bytes(b"x" * 1024 * 1024)
    async with client(app, bob) as c:
        assert (await c.get("/api/terminal/workspace")).json()["used_mb"] == 0
    async with client(app, alice) as c:
        assert (await c.get("/api/terminal/workspace")).json()["used_mb"] == 1.0


async def test_workspace_user_id_query_param_cannot_target_another_user(tmp_path: Path) -> None:
    app, _, alice, bob = await _world(tmp_path, FakeSandbox())
    ws = _workspace(app, "alice@corp.com")
    ws.mkdir(parents=True)
    (ws / "f").write_bytes(b"x" * 1024 * 1024)
    async with client(app, bob) as c:
        r = await c.get("/api/terminal/workspace", params={"user_id": _user_id(app, "alice@corp.com")})
    assert r.json()["used_mb"] == 0


# --- /api/terminal/workspace/clear ----------------------------------------
async def test_clear_wipes_only_own_workspace_and_stops_own_container(tmp_path: Path) -> None:
    sandbox = FakeSandbox()
    app, _, alice, bob = await _world(tmp_path, sandbox)
    a_ws, b_ws = _workspace(app, "alice@corp.com"), _workspace(app, "bob@corp.com")
    for ws in (a_ws, b_ws):
        (ws / "d" / "e").mkdir(parents=True)
        (ws / "d" / "e" / "x").write_text("x")
        (ws / "top.txt").write_text("y")
    vault_file = a_ws.parent / "keep.md"
    vault_file.write_text("vault")
    async with client(app, alice) as c:
        r = await c.post("/api/terminal/workspace/clear")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "removed_entries": 2}
    assert a_ws.is_dir() and list(a_ws.iterdir()) == []
    assert vault_file.read_text() == "vault"  # outside the workspace: untouched
    assert (b_ws / "d" / "e" / "x").read_text() == "x"  # other user: untouched
    assert sandbox.removed == [_user_id(app, "alice@corp.com")]


async def test_clear_without_sandbox_still_wipes(tmp_path: Path) -> None:
    app, _, alice, _ = await _world(tmp_path, None)
    ws = _workspace(app, "alice@corp.com")
    ws.mkdir(parents=True)
    (ws / "a").write_text("1")
    async with client(app, alice) as c:
        r = await c.post("/api/terminal/workspace/clear")
    assert r.json() == {"ok": True, "removed_entries": 1}
    assert list(ws.iterdir()) == []


async def test_clear_missing_workspace_is_a_noop(tmp_path: Path) -> None:
    app, _, alice, _ = await _world(tmp_path, FakeSandbox())
    async with client(app, alice) as c:
        r = await c.post("/api/terminal/workspace/clear")
    assert r.json() == {"ok": True, "removed_entries": 0}


async def test_clear_does_not_follow_symlinks(tmp_path: Path) -> None:
    app, _, alice, _ = await _world(tmp_path, FakeSandbox())
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("keep me")
    ws = _workspace(app, "alice@corp.com")
    ws.mkdir(parents=True)
    os.symlink(outside, ws / "dirlink")
    os.symlink(outside / "secret.txt", ws / "filelink")
    async with client(app, alice) as c:
        r = await c.post("/api/terminal/workspace/clear")
    assert r.json()["removed_entries"] == 2
    assert list(ws.iterdir()) == []  # the links themselves are gone
    assert (outside / "secret.txt").read_text() == "keep me"  # targets survive


async def test_clear_refuses_to_wipe_a_symlinked_workspace(tmp_path: Path) -> None:
    app, _, alice, _ = await _world(tmp_path, FakeSandbox())
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("keep me")
    ws = _workspace(app, "alice@corp.com")
    ws.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(outside, ws)
    async with client(app, alice) as c:
        r = await c.post("/api/terminal/workspace/clear")
    assert r.json() == {"ok": True, "removed_entries": 0}
    assert (outside / "secret.txt").read_text() == "keep me"


async def test_clear_is_not_reachable_by_get(tmp_path: Path) -> None:
    """A GET (link prefetch, CSRF-by-image) falls to the /api catch-all and must wipe nothing."""
    sandbox = FakeSandbox()
    app, _, alice, _ = await _world(tmp_path, sandbox)
    ws = _workspace(app, "alice@corp.com")
    ws.mkdir(parents=True)
    (ws / "a").write_text("1")
    async with client(app, alice) as c:
        await c.get("/api/terminal/workspace/clear")
    assert (ws / "a").exists()
    assert sandbox.removed == []


async def test_clear_unauthenticated_touches_nothing(tmp_path: Path) -> None:
    sandbox = FakeSandbox()
    app, *_ = await _world(tmp_path, sandbox)
    ws = _workspace(app, "alice@corp.com")
    ws.mkdir(parents=True)
    (ws / "a").write_text("1")
    async with client(app) as c:
        assert (await c.post("/api/terminal/workspace/clear")).status_code == 401
    assert (ws / "a").exists()
    assert sandbox.removed == []


async def test_deleted_user_gets_user_not_found(tmp_path: Path) -> None:
    """A valid session whose user row vanished must not crash (500) nor act on anything."""
    app, _, alice, _ = await _world(tmp_path, FakeSandbox())
    uid = _user_id(app, "alice@corp.com")
    store = app.state.platform.store
    real = store.get_user
    calls = {"n": 0}

    def flaky(user_id: str):
        # auth sees the user; the route's own lookup finds nothing (concurrent delete)
        calls["n"] += 1
        return real(user_id) if calls["n"] == 1 else None

    store.get_user = flaky  # type: ignore[method-assign]
    async with client(app, alice) as c:
        r = await c.post("/api/terminal/workspace/clear")
    assert uid
    assert r.status_code == 404
    assert r.json() == {"detail": "user not found", "code": "user_not_found", "params": {}}
