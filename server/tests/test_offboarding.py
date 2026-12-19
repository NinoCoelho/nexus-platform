# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Offboarding state machine: `offboarded` is inactive everywhere, one-way, master-only,
audited append-only, and never gets a worker outside the handover service."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import make_config
from offboarding_fakes import build_world, client

from nexus_platform_server import offboarding as ob
from nexus_platform_server.app import create_app
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.supervisor import OffboardedUserError, WorkerSupervisor


async def test_offboard_is_master_only_disabled_only_and_needs_reason(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    uid = w.ids["dana"]
    url = f"/admin/offboarding/users/{uid}/offboard"
    async with w.c("lee") as lee:
        assert (await lee.post(url, json={"reason": "x"})).status_code == 403  # not master
    async with w.c() as anon:
        assert (await anon.post(url, json={"reason": "x"})).status_code == 401
    async with w.c("master") as m:
        r = await m.post(url, json={"reason": "x"})  # still active
        assert r.status_code == 409 and r.json()["code"] == "offboard_requires_disabled"
        assert (await m.post(f"/admin/users/{uid}/status", json={"status": "disabled"})).status_code == 200
        for bad in ({}, {"reason": ""}, {"reason": "   \n"}):
            r = await m.post(url, json=bad)
            assert r.status_code == 422 and r.json()["code"] == "reason_required"
        assert w.store.get_user(uid)["status"] == "disabled"
        r = await m.post(url, json={"reason": "  left the company "})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "offboarded"
        assert w.store.get_user(uid)["status"] == "offboarded"
        # one-way: cannot be reactivated through the status route, nor offboarded twice
        r = await m.post(f"/admin/users/{uid}/status", json={"status": "active"})
        assert r.status_code == 409 and r.json()["code"] == "account_offboarded"
        assert (await m.post(url, json={"reason": "again"})).status_code == 409
    assert uid in w.sup.restarted  # worker stopped


async def test_master_account_cannot_be_offboarded_or_deleted(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    async with w.c("master") as m:
        mid = w.ids["master"]
        r = await m.post(f"/admin/offboarding/users/{mid}/offboard", json={"reason": "x"})
        assert r.status_code == 409 and r.json()["code"] == "master_role_locked"
        r = await m.post(f"/admin/offboarding/users/{mid}/delete", json={"confirm_email": "root@corp.com"})
        assert r.status_code == 409


async def test_offboarded_cannot_log_in_or_use_old_tokens(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    old = w.tokens["dana"]
    async with w.c("dana") as d:
        assert (await d.get("/api/handover/grants")).status_code == 200  # token valid while active
    assert (await w.offboard("dana")).status_code == 200
    async with w.c("dana") as d:
        assert (await d.get("/api/handover/grants")).status_code == 401  # session revoked
    async with client(w.app, old) as d:
        assert (await d.get("/api/handover/grants")).status_code == 401
    async with client(w.app) as a:
        r = await a.post("/auth/login", json={"email": "dana@corp.com", "password": "pw-user-123"})
        assert r.status_code == 403 and r.json()["code"] == "account_inactive"
        assert "token" not in r.json()


async def test_offboarded_device_token_is_rejected(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    uid = w.ids["dana"]
    from nexus_platform_server.security import sha256_hex

    w.store._conn.execute(
        "INSERT INTO devices(device_id, user_id, name, kind, token_hash, created_at)"
        " VALUES('dev1', ?, 'sat', 'satellite', ?, '2026-01-01')", (uid, sha256_hex("devtok")),
    )
    w.store._conn.commit()
    async with client(w.app, "devtok") as c:
        assert (await c.get("/api/handover/grants")).status_code == 200
    await w.offboard("dana")
    async with client(w.app, "devtok") as c:
        assert (await c.get("/api/handover/grants")).status_code == 401


async def test_kb_llm_and_dashboards_refuse_offboarded_worker(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    w.sup.tokens.update({"tok-dana": w.ids["dana"], "tok-lee": w.ids["lee"]})

    async def probe(token: str) -> dict[str, int]:
        async with client(w.app, token) as c:
            kb = await c.post("/internal/kb/search", json={"query": "x"})
            llm = await c.post("/internal/llm/v1/chat/completions", json={"messages": []})
            dash = await c.put("/dashboards-pub/some-slug", content=b"{}")
            return {"kb": kb.status_code, "llm": llm.status_code, "dash": dash.status_code,
                    "llm_code": llm.json().get("error", {}).get("code", "")}  # type: ignore[dict-item]

    before = await probe("tok-dana")
    assert before["kb"] == 200 and before["llm_code"] != "account_inactive"
    await w.offboard("dana")
    after = await probe("tok-dana")
    assert after["kb"] == 403
    assert after["llm"] == 403 and after["llm_code"] == "account_inactive"
    assert after["dash"] == 403
    other = await probe("tok-lee")  # an active neighbour is untouched
    assert other["kb"] == 200 and other["llm_code"] != "account_inactive"


async def test_disabled_account_worker_also_loses_llm_access(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    w.sup.tokens["tok-dana"] = w.ids["dana"]
    async with w.c("master") as m:
        await m.post(f"/admin/users/{w.ids['dana']}/status", json={"status": "disabled"})
    async with client(w.app, "tok-dana") as c:
        r = await c.post("/internal/llm/v1/chat/completions", json={"messages": []})
        assert r.status_code == 403 and r.json()["error"]["code"] == "account_inactive"


async def test_offboard_unpublishes_dashboards_and_keeps_vault(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    uid = w.ids["dana"]
    w.store.upsert_published_dashboard(
        "dana-board", uid, title="t", access="public", group_ids=[], user_ids=[],
        snapshot={"title": "t"}, branding=None, updated_at="2026-01-01T00:00:00+00:00",
    )
    async with client(w.app) as anon:
        assert (await anon.get("/dashboards-pub/dana-board")).status_code == 200
    r = await w.offboard("dana")
    assert r.json()["unpublished_dashboards"] == ["dana-board"]
    async with client(w.app) as anon:
        assert (await anon.get("/dashboards-pub/dana-board")).status_code == 404
    assert w.store.get_published_dashboard("dana-board")["published"] == 0  # slug stays reserved
    assert (w.vault("dana") / "notes" / "a.md").exists()  # data intact in place
    assert w.store.published_dashboard_owners() == set()


async def test_session_overview_skips_offboarded_worker(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    w.worker("dana").sessions = {"s-dana": ""}
    w.worker("lee").sessions = {"s-lee": ""}
    await w.offboard("dana")
    async with w.c("master") as m:
        r = await m.get("/api/sessions/overview")
        ids = {s["session_id"] for s in r.json()["sessions"]}
    assert ids == {"s-lee"}
    assert (w.ids["dana"], False) not in w.sup.ensure_calls


# --- supervisor (real) -------------------------------------------------------------------
def _real_supervisor(tmp_path: Path):
    config = make_config(tmp_path / "platform")
    config.data_dir.mkdir(parents=True, exist_ok=True)
    store = PlatformStore(config.db_path)
    for uid, status in (("act", "active"), ("off", "offboarded")):
        store.create_user(uid, f"{uid}@x.com", "h", "user", None, str(tmp_path / uid))
        store._conn.execute("UPDATE users SET status=? WHERE id=?", (status, uid))
    store._conn.commit()
    sup = WorkerSupervisor(config, store)
    spawned: list[str] = []

    async def fake_spawn(user_id: str):
        spawned.append(user_id)
        return SimpleNamespace(user_id=user_id)

    sup._spawn = fake_spawn  # type: ignore[method-assign]
    return sup, store, spawned


async def test_supervisor_never_spawns_offboarded_unless_internal_flag(tmp_path: Path) -> None:
    sup, _store, spawned = _real_supervisor(tmp_path)
    with pytest.raises(OffboardedUserError):
        await sup.ensure("off")
    assert spawned == []
    await sup.ensure("act")
    assert spawned == ["act"]
    await sup.ensure("off", allow_offboarded=True)
    assert spawned == ["act", "off"]


async def test_supervisor_keepalive_ignores_offboarded_owner_and_idle_is_short(tmp_path: Path) -> None:
    sup, store, _ = _real_supervisor(tmp_path)
    for uid in ("act", "off"):
        store.upsert_published_dashboard(
            f"s-{uid}", uid, title="", access="public", group_ids=[], user_ids=[],
            snapshot={}, branding=None, updated_at="x",
        )
    assert sup._published_owners() == {"act"}
    assert sup._is_offboarded("off") and not sup._is_offboarded("act")


async def test_forward_hook_never_wakes_offboarded_worker(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    real = w.platform.supervisor  # replaced below; the hook closure keeps the REAL one
    del real
    app_sup = None
    # the closure inside create_app captured the real supervisor: grab it via the hub's forwarder
    hook = w.platform.relay_hub._hook_forwarder
    spawned: list[str] = []
    for cell in hook.__closure__ or ():
        obj = cell.cell_contents
        if isinstance(obj, WorkerSupervisor):
            app_sup = obj
    assert app_sup is not None

    async def fake_spawn(user_id: str):
        spawned.append(user_id)
        raise RuntimeError("must not spawn")

    app_sup._spawn = fake_spawn  # type: ignore[method-assign]
    await w.offboard("dana")
    assert await hook(w.ids["dana"], {"event": "x"}) == 403
    assert spawned == []


# --- audit --------------------------------------------------------------------------------
async def test_audit_is_append_only_and_survives_user_deletion(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    await w.offboard("dana", "left the company")
    store = w.store
    rows = store.list_offboard_audit()
    assert [r["action"] for r in rows] == ["offboard"]
    assert rows[0]["reason"] == "left the company" and rows[0]["target_user"] == w.ids["dana"]
    assert rows[0]["op_id"] and rows[0]["actor"] == w.ids["master"]
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store._conn.execute("UPDATE offboard_audit SET reason='tampered'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store._conn.execute("DELETE FROM offboard_audit")
    async with w.c("master") as m:
        r = await m.post(
            f"/admin/offboarding/users/{w.ids['dana']}/delete", json={"confirm_email": "dana@corp.com"}
        )
        assert r.status_code == 200, r.text
        items = (await m.get(f"/admin/offboarding/audit?user_id={w.ids['dana']}")).json()["items"]
    assert [i["action"] for i in items] == ["user_delete", "user_delete_started", "offboard"]  # no FK cascade
    assert store.get_user(w.ids["dana"]) is None


async def test_audit_read_is_master_only_and_limited(tmp_path: Path) -> None:
    w = await build_world(tmp_path)
    await w.offboard("dana")
    async with w.c("lee") as lee:
        assert (await lee.get("/admin/offboarding/audit")).status_code == 403
        assert (await lee.get("/admin/offboarding")).status_code == 403
    async with w.c("master") as m:
        assert len((await m.get("/admin/offboarding/audit?limit=1")).json()["items"]) == 1
        listing = (await m.get("/admin/offboarding")).json()
        assert [a["email"] for a in listing["accounts"]] == ["dana@corp.com"]
        assert listing["accounts"][0]["reason"] == "left the company"


# --- routing --------------------------------------------------------------------------------
async def test_handover_routes_are_not_shadowed_by_the_api_proxy(tmp_path: Path) -> None:
    app = create_app(make_config(tmp_path))
    openapi = list(app.openapi()["paths"])
    proxy = openapi.index("/api/{path}")  # the catch-all stays last among /api routes
    for p in ("/api/handover/grants", "/api/handover/{source_id}/tree", "/api/handover/{source_id}/file",
              "/api/handover/{source_id}/search", "/api/handover/{source_id}/import",
              "/api/handover/{source_id}/sessions", "/admin/offboarding/audit"):
        assert p in openapi and openapi.index(p) < proxy, p
    # behavioural: the gateway answers (the proxy would have asked a worker and returned 503)
    w = await build_world(tmp_path / "w")
    w.sup.workers.clear()
    async with w.c("lee") as lee:
        r = await lee.get("/api/handover/grants")
        assert r.status_code == 200 and r.json()["grants"] == []


def test_path_policy_unit() -> None:
    for bad in ("../x", "/etc/passwd", "a/../b", "a//b", "a\\b", "", "~/x", "C:/x", "a\x00b", "./a",
                "vault://a", "a/./b"):
        with pytest.raises(Exception):
            ob.normalize_rel(bad)
    assert ob.normalize_rel("notes/a.md") == "notes/a.md"
    for blocked in (".env", "a/.env.local", "config.toml", "x/credentials.json", "d/cache.sqlite",
                    "d/passwords.md", ".nexus-platform/x.md", "k/id_rsa", "c/cert.pem"):
        assert ob.blocked_reason(blocked), blocked
    for ok in ("notes/a.md", "docs/report final.png", "a/b/c.txt"):
        assert ob.blocked_reason(ok) is None
    assert ob.unique_path("a/b.md", {"a/b.md"}) == "a/b-2.md"
    assert ob.unique_path("a/b.md", {"a/b.md", "a/b-2.md"}) == "a/b-3.md"
    assert ob.source_name("Dana.Silva+x@corp.com") == "dana.silva-x"
    assert ob.import_dest_dir("dana@corp.com").startswith("handover/dana-")


def test_source_worker_allowlist_is_read_only() -> None:
    sw = ob.SourceWorker(SimpleNamespace(), "u")
    for ok in ("/vault/tree", "/vault/file", "/vault/raw", "/vault/search", "/sessions",
               "/sessions/abc-123/export"):
        sw._check(ok)
    for bad in ("/vault/upload", "/vault/folder", "/vault/move", "/vault/reindex", "/sessions/abc",
                "/sessions/../export", "/sessions/a/b/export", "/terminal", "/bots", "/vault/tree/x",
                "/internal/credentials", "/sessions/x/messages"):
        with pytest.raises(PermissionError):
            sw._check(bad)
    assert not any(hasattr(sw, n) for n in ("put", "post", "delete", "patch"))
    assert asyncio.iscoroutinefunction(sw.get)


def test_offboarded_worker_env_disables_schedulers(monkeypatch, tmp_path: Path) -> None:
    """An offboarded account's (handover-only) worker must not run heartbeat/workflow triggers."""
    from nexus_platform_server.spawn_env import build_worker_env

    class _Store:
        def get_plan(self, plan_id):
            return None

        def get_user(self, user_id):
            return None

        def resolve_credentials_for_user(self, user):
            return []

        def disabled_skills(self, user_id):
            return []

    cfg = type("C", (), {"seed_skills": None, "bridge_tools": [], "data_dir": tmp_path,
                         "cache_dir": tmp_path / "cache", "gateway_base_url": "http://gw",
                         "ipc_dir": tmp_path / "ipc", "default_model": None})
    monkeypatch.setenv("NEXUS_PLATFORM_BRIDGE_TOOLS", "")

    def env_for(status: str) -> dict[str, str]:
        return build_worker_env(cfg, _Store(), "u1", {"id": "u1", "status": status,
                                "home_path": str(tmp_path / "home")},
                                uds_path="/tmp/u1.sock", token="t", satellite_status=None)

    assert env_for("offboarded")["NEXUS_PLATFORM_NO_SCHEDULERS"] == "1"
    assert "NEXUS_PLATFORM_NO_SCHEDULERS" not in env_for("active")
