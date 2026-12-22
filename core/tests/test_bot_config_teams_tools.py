# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""CRUD behaviour of the coordinator's ``bot_config`` and ``teams`` tools.

Master-chat gating and the "not wired" case are already pinned in
``test_coordinator_tools_gating.py``; here a real ``SessionStore`` +
``ProjectStore`` on ``tmp_path`` back the tools.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from platform_core import coordinator, coordinator_tools as ct
from platform_core.home import set_user_home
from platform_core.server.project_store import ProjectStore
from platform_core.server.routes import bots as bots_routes
from platform_core.server.session_store import SessionStore

MASTER = "master-sid"


class Svc(coordinator.CoordinatorService):
    def __init__(self, store, auto_approve=()):
        super().__init__(store, agent=None, tracker=None)
        self._cfg = SimpleNamespace(session_id=MASTER, auto_approve=list(auto_approve))

    @property
    def config(self):
        return self._cfg


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("NEXUS_PLATFORM_MASTER", raising=False)
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(tmp_path / "vault"))
    set_user_home(tmp_path)
    db = tmp_path / "sessions.sqlite"
    monkeypatch.setattr(bots_routes, "_DB_PATH", db)
    # Coordinator is named "Nico" -> its slug is a reserved handle.
    monkeypatch.setattr(
        "platform_core.config_file.load_cached",
        lambda: SimpleNamespace(coordinator=SimpleNamespace(name="Nico")),
    )
    sessions = SessionStore(db_path=db)
    prev = coordinator.get_service()
    svc = Svc(sessions)
    coordinator.set_service(svc)
    yield SimpleNamespace(sessions=sessions, svc=svc, projects=ProjectStore(db), root=tmp_path)
    coordinator.set_service(prev)
    set_user_home(None)


async def bot(args, sid=MASTER):
    return json.loads(await ct.handle_bot_config(args, sid))


async def teams(args, sid=MASTER):
    return json.loads(await ct.handle_teams(args, sid))


async def mk(name="Ana", **kw):
    out = await bot({"action": "create", "name": name, "confirmed": True, **kw})
    assert out["ok"], out
    return out["bot"]


# ---------------------------------------------------------------- gating


async def test_gating_blocks_mutations_for_non_master(env):
    for args in (
        {"action": "create", "name": "X", "confirmed": True},
        {"action": "delete", "bot": "x", "confirmed": True},
    ):
        out = await bot(args, sid="intruder")
        assert out["ok"] is False and "coordinator" in out["error"]
    assert env.projects.list() == []
    out = await teams({"action": "create", "name": "T", "members": ["x"]}, sid="intruder")
    assert out["ok"] is False and "coordinator" in out["error"]


async def test_platform_master_env_allows_tools(env, monkeypatch):
    monkeypatch.setenv("NEXUS_PLATFORM_MASTER", "1")
    out = await bot({"action": "create", "name": "Ana", "confirmed": True}, sid="anyone")
    assert out["ok"] is True
    assert (await teams({"action": "list"}, sid="anyone"))["ok"] is True


# ---------------------------------------------------------------- bot_config


async def test_list_empty_and_after_create(env):
    assert await bot({"action": "list"}) == {"ok": True, "bots": []}
    b = await mk("Ana", persona="p" * 300, description="d")
    out = await bot({"action": "list"})
    [row] = out["bots"]
    assert row["id"] == b["id"] and row["handle"] == "ana" and row["name"] == "Ana"
    assert row["description"] == "d"
    assert len(row["persona_preview"]) == 200
    assert row["session_count"] == 0


async def test_create_persists_fields_and_vault_folder(env):
    b = await mk("Ana", persona="be nice", instructions="do x", description="desc")
    assert b["handle"] == "ana" and b["vault_path"] == "projects/ana"
    assert (env.root / "vault" / "projects" / "ana" / "README.md").exists()
    got = (await bot({"action": "get", "bot": b["id"]}))["bot"]
    assert (got["persona"], got["instructions"], got["description"]) == ("be nice", "do x", "desc")


async def test_create_requires_name(env):
    for name in (None, "", "   "):
        out = await bot({"action": "create", "name": name, "confirmed": True})
        assert out == {"ok": False, "error": "name is required"}
    assert env.projects.list() == []


async def test_create_ignores_blank_and_non_string_fields(env):
    b = await mk("Ana", persona="   ", instructions=5, description=None)
    got = (await bot({"action": "get", "bot": b["id"]}))["bot"]
    assert got["persona"] == "" and got["instructions"] == "" and got["description"] == ""


async def test_create_needs_confirmation_and_writes_nothing(env):
    out = await bot({"action": "create", "name": "Ana"})
    assert out["ok"] is False and out["needs_confirmation"] is True
    assert env.projects.list() == []
    out = await bot({"action": "create", "name": "Ana", "confirmed": False})
    assert out["needs_confirmation"] is True and env.projects.list() == []


async def test_create_auto_approve_skips_confirmation(env):
    env.svc._cfg.auto_approve = ["all"]
    out = await bot({"action": "create", "name": "Ana"})
    assert out["ok"] is True and len(env.projects.list()) == 1


async def test_create_project_scoped_rule_does_not_approve_creation(env):
    # Creation has no project yet, so only "all"/"*" can pre-approve it.
    env.svc._cfg.auto_approve = ["some-project-id"]
    assert (await bot({"action": "create", "name": "Ana"}))["needs_confirmation"] is True


async def test_handles_and_vault_paths_are_unique(env):
    a = await mk("Ana")
    b = await mk("Ana")
    c = await mk("Ana")
    assert [a["handle"], b["handle"], c["handle"]] == ["ana", "ana-2", "ana-3"]
    assert [a["vault_path"], b["vault_path"], c["vault_path"]] == [
        "projects/ana", "projects/ana-2", "projects/ana-3",
    ]


async def test_reserved_handles_main_and_coordinator_name(env):
    assert (await mk("Main"))["handle"] == "main-bot"
    assert (await mk("Nico"))["handle"] == "nico-bot"
    assert (await mk("NICO"))["handle"] == "nico-bot-2"


async def test_handle_is_ascii_slug_of_name(env):
    assert (await mk("Corsário Ágil!"))["handle"] == "corsario-agil"


async def test_get_by_id_handle_and_at_handle_case_insensitive(env):
    b = await mk("Ana")
    for ref in (b["id"], "ana", "@ana", "  @ANA "):
        out = await bot({"action": "get", "bot": ref})
        assert out["ok"] and out["bot"]["id"] == b["id"]
    assert set(out["bot"]) == {
        "id", "handle", "name", "description", "persona", "instructions", "vault_path",
    }


async def test_get_error_shapes(env):
    assert await bot({"action": "get", "bot": "ghost"}) == {"ok": False, "error": "bot not found: ghost"}
    assert (await bot({"action": "get"}))["error"] == "bot is required (id or @handle)"
    assert (await bot({"action": "get", "bot": "  @ "}))["error"] == "bot is required (id or @handle)"


async def test_unknown_and_missing_action(env):
    assert (await bot({"action": "explode"}))["error"] == "unknown action: explode"
    assert (await bot({}))["error"] == "unknown action: "


async def test_update_needs_confirmation_and_leaves_bot_untouched(env):
    b = await mk("Ana", persona="old")
    out = await bot({"action": "update", "bot": "ana", "persona": "x" * 200})
    assert out["ok"] is False and out["needs_confirmation"] is True
    assert out["bot"]["id"] == b["id"]
    assert out["fields"]["persona"] == "x" * 120 + "…"
    assert (await bot({"action": "get", "bot": "ana"}))["bot"]["persona"] == "old"


async def test_update_applies_fields_and_renames_keep_handle_valid(env):
    b = await mk("Ana", persona="old")
    out = await bot(
        {"action": "update", "bot": "@ana", "persona": "new", "description": "dd", "confirmed": True}
    )
    assert out["ok"] and out["updated_fields"] == ["persona", "description"]
    assert out["bot"]["id"] == b["id"]
    got = (await bot({"action": "get", "bot": b["id"]}))["bot"]
    assert got["persona"] == "new" and got["description"] == "dd" and got["instructions"] == ""
    out = await bot({"action": "update", "bot": b["id"], "name": "Beatriz", "confirmed": True})
    assert out["ok"] and out["bot"]["name"] == "Beatriz"


async def test_update_sets_model(env):
    b = await mk("Ana")
    assert (await bot({"action": "update", "bot": b["id"], "model": "m1", "confirmed": True}))["ok"]
    assert env.projects.get(b["id"]).model == "m1"


async def test_update_auto_approve_by_project_id_and_all(env):
    b = await mk("Ana")
    other = await mk("Beto")
    env.svc._cfg.auto_approve = [b["id"].upper()]
    assert (await bot({"action": "update", "bot": "ana", "persona": "p"}))["ok"] is True
    assert (await bot({"action": "update", "bot": "beto", "persona": "p"}))["needs_confirmation"] is True
    env.svc._cfg.auto_approve = ["all"]
    assert (await bot({"action": "update", "bot": other["id"], "persona": "p"}))["ok"] is True


async def test_update_errors(env):
    await mk("Ana")
    out = await bot({"action": "update", "bot": "ana", "confirmed": True})
    assert out["ok"] is False and out["error"].startswith("nothing to update")
    out = await bot({"action": "update", "bot": "ana", "persona": "  ", "confirmed": True})
    assert out["error"].startswith("nothing to update")
    assert (await bot({"action": "update", "bot": "ghost", "persona": "p", "confirmed": True}))[
        "error"
    ] == "bot not found: ghost"
    assert (await bot({"action": "update", "persona": "p", "confirmed": True}))["ok"] is False


async def test_delete_needs_confirmation_and_keeps_bot(env):
    b = await mk("Ana")
    out = await bot({"action": "delete", "bot": "ana"})
    assert out["ok"] is False and out["needs_confirmation"] is True
    assert out["bot"] == {"id": b["id"], "handle": "ana", "name": "Ana"}
    assert env.projects.get(b["id"]) is not None


async def test_delete_removes_bot_by_handle_and_id(env):
    a = await mk("Ana")
    c = await mk("Carla")
    out = await bot({"action": "delete", "bot": "@ana", "confirmed": True})
    assert out == {"ok": True, "deleted": True, "sessions_archived": 0, "sessions_deleted": 0}
    assert env.projects.get(a["id"]) is None
    assert (await bot({"action": "delete", "bot": c["id"], "confirmed": True}))["ok"]
    assert (await bot({"action": "list"}))["bots"] == []
    assert (await bot({"action": "get", "bot": "ana"}))["ok"] is False


async def test_delete_auto_approve(env):
    b = await mk("Ana")
    env.svc._cfg.auto_approve = [b["id"]]
    assert (await bot({"action": "delete", "bot": "ana"}))["ok"] is True


async def test_delete_chats_modes(env):
    for mode, archived, deleted in (("archive", 1, 0), ("delete", 0, 1), ("keep", 0, 0)):
        b = await mk(f"Bot {mode}")
        s = env.sessions.create("hello", b["id"])
        out = await bot({"action": "delete", "bot": b["id"], "chats": mode, "confirmed": True})
        assert out["ok"], out
        assert (out["sessions_archived"], out["sessions_deleted"]) == (archived, deleted)
        if mode == "delete":
            assert env.sessions.get(s.id) is None
        else:
            assert env.sessions.get(s.id) is not None


async def test_delete_bad_chats_mode_keeps_bot(env):
    b = await mk("Ana")
    out = await bot({"action": "delete", "bot": "ana", "chats": "nuke", "confirmed": True})
    assert out["ok"] is False and "chats must be archive|delete|keep" in out["error"]
    assert out["error"].startswith("delete failed")
    assert env.projects.get(b["id"]) is not None


async def test_delete_unknown_bot(env):
    assert (await bot({"action": "delete", "bot": "ghost", "confirmed": True}))[
        "error"
    ] == "bot not found: ghost"
    assert (await bot({"action": "delete", "confirmed": True}))["error"].startswith("bot is required")


async def test_delete_main_is_protected(env):
    # "main" is the coordinator's internal id; no bot can own it, so the
    # lookup fails; the impl-level guard is pinned directly as well.
    out = await bot({"action": "delete", "bot": "main", "confirmed": True})
    assert out["ok"] is False
    with pytest.raises(Exception) as ei:
        await bots_routes._delete_bot_impl(env.sessions, "main", "archive")
    assert "main bot cannot be deleted" in str(ei.value.detail)


async def test_delete_main_protected_even_if_a_project_has_that_id(env):
    # A row whose id is literally "main" must still survive the tool.
    import sqlite3

    b = await mk("Ana")
    conn = sqlite3.connect(env.root / "sessions.sqlite")
    conn.execute("UPDATE projects SET id = 'main' WHERE id = ?", (b["id"],))
    conn.commit()
    conn.close()
    out = await bot({"action": "delete", "bot": "main", "confirmed": True})
    assert out["ok"] is False and "main bot cannot be deleted" in out["error"]
    assert env.projects.get("main") is not None


# ---------------------------------------------------------------- teams


async def test_teams_list_empty_and_ignores_non_team_sessions(env):
    assert await teams({"action": "list"}) == {"ok": True, "teams": []}
    env.sessions.create("plain chat", None)
    assert (await teams({"action": "list"}))["teams"] == []


async def test_teams_create_with_ids_and_handles_first_is_lead(env):
    a, b, c = await mk("Ana"), await mk("Beto"), await mk("Carla")
    out = await teams(
        {"action": "create", "name": "Squad", "members": [c["id"], "@ana", "beto"]}
    )
    assert out["ok"] is True
    assert out["team"] == {"name": "Squad", "members": [c["id"], a["id"], b["id"]], "mode": "lead"}
    # Session lives under the lead.
    assert env.projects.get_project_for_session(out["session_id"]).id == c["id"]
    assert env.sessions.get(out["session_id"]).title == "Squad"


async def test_teams_create_round_mode_and_dedup(env):
    a = await mk("Ana")
    out = await teams(
        {"action": "create", "name": "R", "members": ["ana", a["id"], "@Ana"], "mode": "round"}
    )
    assert out["ok"] and out["team"]["mode"] == "round"
    assert out["team"]["members"] == [a["id"]]


async def test_teams_create_error_shapes(env):
    await mk("Ana")
    out = await teams({"action": "create", "name": "T", "members": ["ana", "ghost"]})
    assert out == {"ok": False, "error": "bot not found: ghost"}
    out = await teams({"action": "create", "name": "T", "members": []})
    assert out["ok"] is False and "at least one existing bot" in out["error"]
    assert out["error"].startswith("create failed")
    out = await teams({"action": "create", "name": "  ", "members": ["ana"]})
    assert "name is required" in out["error"]
    out = await teams({"action": "create", "name": "T", "members": ["ana"], "mode": "chaos"})
    assert "mode must be lead|round" in out["error"]
    assert (await teams({"action": "list"}))["teams"] == []


async def test_teams_create_has_no_confirmation_gate(env):
    # Creating a team is a low-risk new chat: no confirmed flag, no auto_approve.
    await mk("Ana")
    assert env.svc._cfg.auto_approve == []
    assert (await teams({"action": "create", "name": "T", "members": ["ana"]}))["ok"] is True


async def test_teams_list_reports_members_with_handles(env):
    a, b = await mk("Ana"), await mk("Beto")
    created = await teams({"action": "create", "name": "Squad", "members": ["ana", "beto"], "mode": "round"})
    out = await teams({"action": "list"})
    [t] = out["teams"]
    assert t["session_id"] == created["session_id"]
    assert t["name"] == "Squad" and t["mode"] == "round" and t["title"] == "Squad"
    assert t["members"] == [{"id": a["id"], "handle": "ana"}, {"id": b["id"], "handle": "beto"}]


async def test_teams_list_shows_question_mark_for_deleted_member(env):
    a, b = await mk("Ana"), await mk("Beto")
    await teams({"action": "create", "name": "Squad", "members": ["ana", "beto"]})
    assert (await bot({"action": "delete", "bot": "beto", "confirmed": True}))["ok"]
    [t] = (await teams({"action": "list"}))["teams"]
    assert t["members"] == [{"id": a["id"], "handle": "ana"}, {"id": b["id"], "handle": "?"}]


async def test_teams_update_name_mode_members_and_lead_move(env):
    a, b = await mk("Ana"), await mk("Beto")
    sid = (await teams({"action": "create", "name": "Squad", "members": ["ana"]}))["session_id"]
    out = await teams(
        {"action": "update", "session_id": sid, "name": "Crew", "mode": "round", "members": ["@beto", a["id"]]}
    )
    assert out["ok"] is True
    assert out["team"] == {"name": "Crew", "members": [b["id"], a["id"]], "mode": "round"}
    assert env.projects.get_project_for_session(sid).id == b["id"]
    assert env.sessions.get(sid).title == "Crew"
    [t] = (await teams({"action": "list"}))["teams"]
    assert t["name"] == "Crew" and [m["handle"] for m in t["members"]] == ["beto", "ana"]


async def test_teams_update_partial_keeps_other_fields(env):
    a = await mk("Ana")
    sid = (await teams({"action": "create", "name": "Squad", "members": ["ana"], "mode": "round"}))["session_id"]
    out = await teams({"action": "update", "session_id": sid, "name": "Renamed"})
    assert out["team"] == {"name": "Renamed", "members": [a["id"]], "mode": "round"}


async def test_teams_update_error_shapes(env):
    await mk("Ana")
    sid = (await teams({"action": "create", "name": "Squad", "members": ["ana"]}))["session_id"]
    assert await teams({"action": "update"}) == {"ok": False, "error": "session_id is required"}
    assert (await teams({"action": "update", "session_id": "  "}))["error"] == "session_id is required"
    plain = env.sessions.create("plain", None).id
    assert await teams({"action": "update", "session_id": plain, "name": "x"}) == {
        "ok": False, "error": "session has no team",
    }
    assert await teams({"action": "update", "session_id": "nope"}) == {
        "ok": False, "error": "session has no team",
    }
    out = await teams({"action": "update", "session_id": sid, "members": ["ghost"]})
    assert out == {"ok": False, "error": "bot not found: ghost"}
    # An invalid mode is ignored by the route, the team stays valid.
    out = await teams({"action": "update", "session_id": sid, "mode": "chaos"})
    assert out["ok"] and out["team"]["mode"] == "lead"


async def test_teams_unknown_action(env):
    assert (await teams({"action": "delete"}))["error"] == "unknown action: delete"
