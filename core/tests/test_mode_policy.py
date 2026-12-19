# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Plan-mode policy: completeness, behavioural canary, dispatch wrapper,
vault storage guard and sub-agent inheritance (plan §3a, layers 1-4)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from loom.tools import ToolRegistry, ToolResult

import platform_core.config_file as config_file
import platform_core.home as home_module
import platform_core.vault as vault
from platform_core.agent import mode_policy as mp
from platform_core.agent._loom_bridge.registry import AgentHandlers, build_tool_registry
from platform_core.agent.chat_mode import CURRENT_MODE
from platform_core.agent.context import CURRENT_SESSION_ID
from platform_core.agent.llm import ToolSpec
from platform_core.vault_rules import ReservedPathError


# ---------------------------------------------------------------- fixtures


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    """Temp home + vault + config so nothing touches ~/.nexus-platform."""
    home = tmp_path / "home"
    vroot = home / "vault"
    vroot.mkdir(parents=True)
    monkeypatch.setattr(home_module, "_ROOT", home)
    monkeypatch.setattr(vault, "_VAULT_ROOT", vroot)
    monkeypatch.setattr(config_file, "CONFIG_PATH", home / "config.toml")
    monkeypatch.setattr(config_file, "_cache", None, raising=False)
    (vroot / "note.md").write_text("---\ntags: [a]\n---\n# Note\nhello [[other]]\n")
    (vroot / "other.md").write_text("# Other\n")
    (vroot / "data.csv").write_text("a,b\n1,2\n3,4\n")
    tok = CURRENT_SESSION_ID.set("sess-mode")
    yield home
    CURRENT_SESSION_ID.reset(tok)


@pytest.fixture(autouse=True)
def _clean_rejects():
    mp._REJECTS.clear()
    yield
    mp._REJECTS.clear()


@pytest.fixture()
def real_registry(env, monkeypatch) -> ToolRegistry:
    """The real registry, every optional tool switched on."""
    from platform_core.skills.registry import SkillRegistry
    import platform_core.tools.acp_call as acp
    import platform_core.tools.agent_delegate as deleg

    monkeypatch.setattr(acp, "acp_is_configured", lambda: True)
    monkeypatch.setattr(deleg, "agent_delegate_is_configured", lambda: True)
    return build_tool_registry(
        skill_registry=SkillRegistry(env / "skills"), handlers=AgentHandlers()
    )


def _action_enum(spec: Any) -> list[str] | None:
    props = (spec.parameters or {}).get("properties", {})
    enum = (props.get("action") or {}).get("enum")
    return list(enum) if enum else None


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _in_mode(mode: str):
    class _Ctx:
        def __enter__(self):
            self.tok = CURRENT_MODE.set(mode)

        def __exit__(self, *a):
            CURRENT_MODE.reset(self.tok)

    return _Ctx()


# ------------------------------------------------- (a) completeness / pins


def test_every_registered_tool_action_is_classified(real_registry):
    problems = []
    for name, handler in real_registry._handlers.items():
        enum = _action_enum(handler.tool)
        ro = mp.READ_ONLY.get(name, frozenset())
        mu = mp.MUTATING.get(name, frozenset())
        if not ro and not mu:
            problems.append(f"{name}: tool is in neither READ_ONLY nor MUTATING")
            continue
        if enum is None:
            if mp.ANY not in (ro | mu):
                problems.append(f"{name}: no action enum, so it must be ANY in one table")
            continue
        for action in enum:
            if action not in ro and action not in mu and mp.ANY not in (ro | mu):
                problems.append(f"{name}.{action}: unclassified")
    assert not problems, "\n".join(problems)


def test_plan_revise_allowed_in_plan_mode_progress_denied():
    assert mp.allows("plan", {"action": "revise"})
    for a in ("update_step", "advance_phase", "approve_phase", "set_status"):
        assert not mp.allows("plan", {"action": a})
    assert not mp.allows("plan", {})


def test_tables_are_consistent():
    for name in set(mp.READ_ONLY) & set(mp.MUTATING):
        ro, mu = mp.READ_ONLY[name], mp.MUTATING[name]
        assert not (ro & mu), f"{name}: action in both tables: {ro & mu}"
        assert mp.ANY not in ro and mp.ANY not in mu, f"{name}: ANY mixed with actions"


def test_policy_actions_exist_in_real_enums(real_registry):
    """A typo'd or stale action in the table would silently never match."""
    for table in (mp.READ_ONLY, mp.MUTATING):
        for name, actions in table.items():
            h = real_registry._handlers.get(name)
            if h is None or mp.ANY in actions:
                continue
            enum = _action_enum(h.tool)
            assert enum is not None, name
            assert actions <= set(enum), f"{name}: unknown actions {actions - set(enum)}"


PINNED_MUTATING = (
    "terminal", "terminal_job", "http_call", "acp_call", "agent_delegate",
    "spawn_subagents", "bot_consult", "socket", "filesystem", "net_check",
    "sys_check", "notify_user", "session_dispatch", "dispatch_card",
    "workspace_transfer", "memory_write", "skill_manage", "edit_profile",
    "vault_write", "ocr_image", "team_package", "kb_propose",
)


@pytest.mark.parametrize("tool", PINNED_MUTATING)
def test_pinned_executors_stay_mutating(tool):
    assert tool in mp.MUTATING
    assert tool not in mp.READ_ONLY
    assert not mp.allows(tool, {"action": "read"})
    assert not mp.allows(tool, {})


def test_workflow_run_and_device_actions_pinned():
    assert "run" in mp.MUTATING["workflow_manage"]
    assert "run" not in mp.READ_ONLY["workflow_manage"]
    assert {"write"} <= mp.MUTATING["filesystem"]


def test_deny_by_default():
    assert not mp.allows("brand_new_tool", {"action": "list"})
    assert not mp.allows("kanban_manage", {"action": "delete_card"})
    assert not mp.allows("kanban_manage", {"action": "bogus"})
    assert not mp.allows("kanban_manage", {})
    assert not mp.allows("kanban_manage", {"action": None})
    assert not mp.allows("kanban_manage", {"action": ["view"]})
    assert not mp.allows("kanban_manage", None)
    assert mp.allows("kanban_manage", {"action": "view"})
    assert mp.allows("plan", {"action": "create"})
    for a in ("update_step", "advance_phase", "approve_phase", "set_status", "bogus"):
        assert not mp.allows("plan", {"action": a})
    assert not mp.allows("plan", {})
    assert mp.allows("ask_user", {})


# ------------------------------------------------- (b) behavioural canary

# Entries skipped by the canary, each with a reason. Everything else that is
# registered in the real registry is executed.
CANARY_SKIP = {
    "web_search": "needs a configured search provider + network; not registered in the test registry",
    "web_scrape": "needs network/browser; not registered in the test registry",
    "page": "needs a live browser extension handler; handler unwired in tests (returns an error)",
    "browser": "needs a managed Chrome; handler unwired in tests (returns an error)",
    "kb_search": "worker-registered gateway proxy; not in core registry",
    "kb_read": "worker-registered gateway proxy; not in core registry",
    "list_devices": "worker-registered gateway proxy; not in core registry",
    "ask_user": "interactive HITL; handler unwired in tests (returns an error)",
    "plan": "writes plans/ by design; covered by test_plan_tool.py and the vault guard tests",
}

MINIMAL_ARGS: dict[str, dict[str, Any]] = {
    "vault_read": {"path": "note.md"},
    "vault_search": {"query": "hello"},
    "vault_semantic_search": {"query": "hello"},
    "vault_backlinks": {"path": "other.md"},
    "vault_csv": {"path": "data.csv"},
    "memory_read": {"key": "nothing"},
    "nexus_kb_search": {"query": "x"},
    "skill_view": {"name": "does-not-exist"},
    "show_kanban": {"path": "kanban/none.md"},
    "show_data_table": {"path": "tables/none.md"},
    "show_dashboard_widget": {"folder": "dash", "widget_id": "w"},
    "visualize_table": {"path": "data.csv", "x": "a", "y": "b"},
    "kanban_manage": {"path": "kanban/none.md"},
    "history_recall": {"query": "hello", "ref": "msg:1"},
    "nexus_sessions": {"session_id": "x"},
    "workflow_manage": {"id": "none"},
    "bot_config": {"id": "none", "handle": "none"},
}


def _fingerprint(root: Path) -> tuple[dict[str, str], dict[str, int]]:
    files: dict[str, str] = {}
    counts: dict[str, int] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if p.name.endswith(("-wal", "-shm")):
            continue  # sqlite journal noise; row counts below cover content
        if p.suffix in {".db", ".sqlite", ".sqlite3"}:
            try:
                con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
                for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                    counts[f"{rel}:{t}"] = con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
                con.close()
            except sqlite3.Error:
                pass
            continue
        files[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return files, counts


def _canary_cases():
    for name, actions in sorted(mp.READ_ONLY.items()):
        if name in CANARY_SKIP:
            continue
        for action in sorted(actions):
            yield name, action


@pytest.mark.parametrize("tool,action", list(_canary_cases()))
def test_read_only_entries_do_not_change_state(real_registry, env, tool, action):
    handler = real_registry._handlers.get(tool)
    if handler is None:
        pytest.fail(
            f"{tool} is READ_ONLY but not registered: add it to CANARY_SKIP with a reason"
        )
    args = dict(MINIMAL_ARGS.get(tool, {}))
    if action != mp.ANY:
        args["action"] = action
    vault_root = env / "vault"

    def call() -> Any:
        with _in_mode("plan"):
            try:
                return run(handler.invoke(args))
            except Exception:  # noqa: BLE001 - a crash is fine; a side effect is not
                return None

    # The vault must never change, not even on the first call. Everything else
    # under the home dir is compared after one warm-up call, because tools
    # lazily create their own empty infrastructure (sqlite files, default
    # config, seeded skills) on first use; real writes show up as row/hash
    # changes on the second call or as vault changes on the first.
    vault_before = _fingerprint(vault_root)
    res = call()
    assert _fingerprint(vault_root) == vault_before, f"{tool}.{action} changed the vault ({res!r})"
    before = _fingerprint(env)
    res = call()
    assert _fingerprint(env) == before, f"{tool}.{action} changed state ({res!r})"


def test_canary_skip_reasons_are_documented():
    assert all(len(r) > 10 for r in CANARY_SKIP.values())
    assert set(CANARY_SKIP) <= set(mp.READ_ONLY)


# ------------------------------------------------------------- (c) wrapper


def _toy_registry() -> tuple[ToolRegistry, list[str]]:
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler

    ran: list[str] = []
    reg = ToolRegistry()

    def add(name: str, actions: list[str] | None = None):
        props: dict[str, Any] = {}
        if actions:
            props["action"] = {"type": "string", "enum": actions}
        spec = ToolSpec(name=name, description=name, parameters={"type": "object", "properties": props})

        async def fn(args: dict, _n=name):
            ran.append(f"{_n}:{args.get('action', '')}")
            return "ok"

        reg.register(_SimpleToolHandler(spec, fn))

    add("terminal")
    add("vault_read")
    add("vault_write")
    add("plan", ["create", "get"])
    add("kanban_manage", ["view", "delete_card"])
    add("mystery_tool")
    mp.install_mode_guard(reg)
    return reg, ran


def _names(reg: ToolRegistry) -> set[str]:
    return {s.name for s in reg.specs()}


def test_plan_mode_hides_and_rejects_mutating():
    reg, ran = _toy_registry()
    with _in_mode("plan"):
        assert _names(reg) == {"vault_read", "plan", "kanban_manage"}
        for name, args in [
            ("terminal", {}), ("vault_write", {}), ("mystery_tool", {}),
            ("kanban_manage", {"action": "delete_card"}), ("kanban_manage", {}),
            ("kanban_manage", {"action": "nope"}),
        ]:
            mp.reset_turn("")  # one rejection per turn: first-rejection text
            res = run(reg.dispatch(name, args))
            assert res.is_error and res.text == mp.DENY_MESSAGE, (name, args)
        assert ran == []


def test_plan_mode_allows_readers_and_plan():
    reg, ran = _toy_registry()
    with _in_mode("plan"):
        for name, args in [
            ("vault_read", {}), ("plan", {"action": "create"}),
            ("kanban_manage", {"action": "view"}),
        ]:
            assert not run(reg.dispatch(name, args)).is_error
    assert ran == ["vault_read:", "plan:create", "kanban_manage:view"]


def test_unregistered_name_is_not_swallowed_in_plan_mode():
    reg, _ = _toy_registry()
    with _in_mode("plan"):
        res = run(reg.dispatch("does_not_exist", {}))
    assert res.is_error and res.text != mp.DENY_MESSAGE  # normal "unknown tool" error


@pytest.mark.parametrize("mode", ["auto", "execute", "garbage"])
def test_other_modes_are_pass_through(mode):
    reg, ran = _toy_registry()
    with _in_mode(mode):
        assert _names(reg) == {
            "terminal", "vault_read", "vault_write", "plan", "kanban_manage",
            "mystery_tool",
        }
        for name, args in [("terminal", {}), ("kanban_manage", {"action": "delete_card"})]:
            assert not run(reg.dispatch(name, args)).is_error
    assert ran == ["terminal:", "kanban_manage:delete_card"]


def test_default_mode_is_auto_pass_through():
    reg, ran = _toy_registry()
    assert not run(reg.dispatch("terminal", {})).is_error


def test_mode_guard_is_installed_in_real_registry(real_registry):
    with _in_mode("plan"):
        names = _names(real_registry)
        assert "terminal" not in names and "vault_write" not in names
        assert {"vault_read", "plan"} <= names
        res = run(real_registry.dispatch("terminal", {"command": "echo hi"}))
        assert res.is_error and res.text == mp.DENY_MESSAGE
    with _in_mode("auto"):
        assert "terminal" in _names(real_registry)


def test_mcp_denied_unless_allowlisted(monkeypatch):
    from loom.mcp.handler import McpToolHandler

    async def call(name, args):
        return ToolResult(text="mcp ran")

    reg = ToolRegistry()
    reg.register(McpToolHandler("search", "d", {"type": "object"}, call, namespace="srv",
                                meta={"readOnlyHint": True}))
    mp.install_mode_guard(reg)
    cfg = config_file.NexusConfig()
    monkeypatch.setattr(config_file, "load_cached", lambda: cfg)
    with _in_mode("plan"):
        assert _names(reg) == set()
        assert run(reg.dispatch("srv__search", {})).text == mp.DENY_MESSAGE
        cfg.modes.plan.mcp_read_only = ["srv:search"]
        assert _names(reg) == {"srv__search"}
        assert run(reg.dispatch("srv__search", {})).text == "mcp ran"


def test_mcp_allowlist_round_trips_config(env):
    cfg = config_file.NexusConfig()
    assert cfg.modes.plan.mcp_read_only == []
    cfg.modes.plan.mcp_read_only = ["srv:search"]
    config_file.save(cfg)
    assert config_file.load().modes.plan.mcp_read_only == ["srv:search"]


# --------------------------------------------------------- (d) vault guard


def test_vault_guard_blocks_outside_plans_in_plan_mode(env):
    with _in_mode("plan"):
        for fn in (
            lambda: vault.write_file("note.md", "x"),
            lambda: vault.write_file("plans/../note.md", "x"),
            lambda: vault.write_file("vault://note.md", "x"),
            lambda: vault.write_file_bytes("img.png", b"x"),
            lambda: vault.delete("other.md"),
            lambda: vault.move("other.md", "plans/other.md"),
            lambda: vault.move("plans/x.md", "other.md"),
        ):
            with pytest.raises(ReservedPathError, match="plan mode"):
                fn()
    assert (env / "vault" / "note.md").read_text().startswith("---")
    assert (env / "vault" / "other.md").exists()


def test_vault_guard_logs_violation(env, caplog):
    with _in_mode("plan"), caplog.at_level("WARNING"):
        with pytest.raises(ReservedPathError):
            vault.write_file("note.md", "x")
    assert "plan-mode policy violation" in caplog.text


def test_vault_guard_allows_plans_dir_in_plan_mode(env):
    with _in_mode("plan"):
        vault.write_file("plans/p.md", "# p")
        vault.write_file_bytes("plans/p.bin", b"1")
        vault.move("plans/p.md", "plans/q.md")
        vault.delete("plans/q.md")
    assert (env / "vault" / "plans" / "p.bin").exists()


@pytest.mark.parametrize("mode", ["auto", "execute"])
def test_vault_guard_allows_everything_otherwise(env, mode):
    with _in_mode(mode):
        vault.write_file("note.md", "new")
        vault.write_file_bytes("img.png", b"1")
        vault.move("other.md", "moved.md")
        vault.delete("moved.md")
    assert (env / "vault" / "note.md").read_text() == "new"


def test_vault_guard_default_context_is_auto(env):
    vault.write_file("note.md", "new")


# ----------------------------------------------------- (e) sub-agent / API


def test_child_task_inherits_parent_mode(env):
    """Sub-agents run as tasks created inside the parent's context
    (app_subagents.py gathers coroutines), so they copy CURRENT_MODE."""
    seen: dict[str, str] = {}

    async def child():
        from platform_core.agent.chat_mode import current_mode

        seen["child"] = current_mode()
        try:
            vault.write_file("note.md", "child write")
        except ReservedPathError:
            seen["blocked"] = "yes"

    async def parent():
        tok = CURRENT_MODE.set("plan")
        try:
            await asyncio.gather(asyncio.create_task(child()), child())
        finally:
            CURRENT_MODE.reset(tok)

    run(parent())
    assert seen == {"child": "plan", "blocked": "yes"}


def test_chat_request_accepts_mode():
    from platform_core.agent.chat_mode import normalize_mode
    from platform_core.server.schemas import ChatRequest

    assert ChatRequest(message="x").mode is None
    assert ChatRequest(message="x", mode="plan").mode == "plan"
    assert normalize_mode(ChatRequest(message="x", mode="PLAN").mode) == "plan"
    assert normalize_mode("rm -rf") == "auto"


# ------------------------------------------------- rejection text variants


def test_rejection_without_plan_then_stop_then_reset_on_new_turn():
    reg, _ = _toy_registry()
    with _in_mode("plan"):
        assert run(reg.dispatch("terminal", {})).text == mp.DENY_MESSAGE
        assert run(reg.dispatch("terminal", {})).text == mp.STOP_MESSAGE
        assert run(reg.dispatch("vault_write", {})).text == mp.STOP_MESSAGE
        mp.reset_turn("")  # next turn
        assert run(reg.dispatch("terminal", {})).text == mp.DENY_MESSAGE


def test_rejection_with_active_plan_says_approve_then_stop(env):
    from platform_core import vault_plans as vp

    vp.create_plan(
        "T", "c", [{"name": "P", "gate": "auto", "steps": ["a"], "exit_check": "x"}],
        "sess-mode",
    )
    reg, _ = _toy_registry()
    with _in_mode("plan"):
        first = run(reg.dispatch("terminal", {}))
        assert first.is_error and first.text == mp.PLAN_READY_MESSAGE
        assert "Execute" in first.text and "plan card" in first.text
        assert run(reg.dispatch("terminal", {})).text == mp.STOP_MESSAGE


def test_rejection_counter_is_per_session_and_capped(monkeypatch):
    reg, _ = _toy_registry()
    with _in_mode("plan"):
        tok = CURRENT_SESSION_ID.set("other-sess")
        try:
            assert run(reg.dispatch("terminal", {})).text == mp.DENY_MESSAGE
        finally:
            CURRENT_SESSION_ID.reset(tok)
        assert run(reg.dispatch("terminal", {})).text == mp.DENY_MESSAGE  # sess-mode unaffected
    for i in range(mp._REJECTS_CAP + 50):
        tok = CURRENT_SESSION_ID.set(f"s{i}")
        try:
            with _in_mode("plan"):
                run(reg.dispatch("terminal", {}))
        finally:
            CURRENT_SESSION_ID.reset(tok)
    assert len(mp._REJECTS) <= mp._REJECTS_CAP


def test_active_plan_lookup_failure_falls_back(monkeypatch):
    import platform_core.vault_plans.store as st

    monkeypatch.setattr(st, "active_plan", lambda sid: (_ for _ in ()).throw(RuntimeError("x")))
    reg, _ = _toy_registry()
    with _in_mode("plan"):
        assert run(reg.dispatch("terminal", {})).text == mp.DENY_MESSAGE
