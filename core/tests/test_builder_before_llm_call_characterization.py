"""Characterization of the ``before_llm_call`` hook built by ``build_loom_agent``."""

from __future__ import annotations

from types import SimpleNamespace

import loom.types as lt
import pytest

from platform_core import config_file
from platform_core import home as home_module
from platform_core import vault
from platform_core.agent import bots as bots_mod
from platform_core.agent._loom_bridge.registry import AgentHandlers
from platform_core.agent.context import (
    CONSULT_GUEST,
    CONTEXT_PRESSURE,
    CURRENT_SESSION_ID,
    TOOL_BUDGET_EXCEEDED,
    TURN_NOTE,
)
from platform_core.agent.loop import _builder
from platform_core.skills.registry import SkillRegistry


class _Cfg:
    ui = SimpleNamespace(language="en")
    agent = SimpleNamespace(default_model="m1", max_iterations=7)
    search = scrape = browser = None
    models: list = []


@pytest.fixture()
def hook(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "vault").mkdir(parents=True)
    monkeypatch.setattr(home_module, "_ROOT", home)
    monkeypatch.setattr(vault, "_VAULT_ROOT", home / "vault")
    monkeypatch.setattr(config_file, "CONFIG_PATH", home / "config.toml")
    monkeypatch.setattr(config_file, "_cache", None, raising=False)
    calls: list[dict] = []

    def fake_prompt(registry, **kw):
        calls.append(kw)
        return "PROMPT"

    monkeypatch.setattr(_builder, "build_system_prompt", fake_prompt)
    traces: list = []
    agent = _builder.build_loom_agent(
        nexus_provider=SimpleNamespace(),
        registry=SkillRegistry(tmp_path / "skills"),
        handlers=AgentHandlers(),
        provider_registry=None,
        get_nexus_cfg=lambda: _Cfg(),
        get_chosen_model=lambda: None,
        get_turn_trace=lambda: None,
        on_trace_event=lambda k, p=None: traces.append((k, p)),
        tool_allowlist={"vault_read"},  # skip the process-global overhead measurement
    )
    calls.clear()
    return SimpleNamespace(agent=agent, cfg=agent._config, calls=calls, traces=traces, mp=monkeypatch)


def _msgs(*pairs):
    return [lt.ChatMessage(role=r, content=c) for r, c in pairs]


def _project(hook, project, *, coordinator=False):
    from platform_core import coordinator as coord_mod
    from platform_core.server.project_store import ProjectStore

    hook.mp.setattr(ProjectStore, "__init__", lambda self, *a, **k: None)
    hook.mp.setattr(ProjectStore, "get_project_for_session", lambda self, sid: project)
    hook.mp.setattr(
        coord_mod, "get_service",
        lambda: SimpleNamespace(is_coordinator=lambda sid: coordinator),
    )


def test_config_wiring(hook):
    c = hook.cfg
    assert c.max_iterations == 7 and c.model == "m1"
    assert c.max_compaction_attempts == 3
    assert c.choose_model([]) == "m1"
    assert c.context_window("unknown-model-xyz") > 0


def test_plain_turn_strips_system_and_counts_iterations(hook):
    out = hook.cfg.before_llm_call(
        _msgs((lt.Role.SYSTEM, "stale"), (lt.Role.USER, "hi"), (lt.Role.ASSISTANT, "yo"))
    )
    assert [m.role for m in out] == [lt.Role.SYSTEM, lt.Role.USER, lt.Role.ASSISTANT]
    assert out[0].content == "PROMPT"
    kw = hook.calls[-1]
    assert kw["project"] is None and kw["coordinator"] is False
    assert kw["coordinator_guest"] is False and kw["language"] == "en"
    assert ("iter", {"n": 1}) in hook.traces
    hook.cfg.before_llm_call(_msgs((lt.Role.USER, "hi")))
    assert ("iter", {"n": 2}) in hook.traces
    hook.cfg.on_after_turn(SimpleNamespace(reply="r"))
    hook.cfg.before_llm_call(_msgs((lt.Role.USER, "hi")))
    assert hook.traces[-1] == ("iter", {"n": 1})


def test_carried_context_budget_and_pressure_folded_into_prompt(hook):
    t1 = TOOL_BUDGET_EXCEEDED.set(True)
    t2 = CONTEXT_PRESSURE.set("<PRESSURE>")
    try:
        out = hook.cfg.before_llm_call(
            _msgs(
                (lt.Role.SYSTEM, "[Session Memory\nnotes"),
                (lt.Role.SYSTEM, "old prompt"),
                (lt.Role.SYSTEM, "[nx:elided] x"),
                (lt.Role.USER, "hi"),
            )
        )
    finally:
        TOOL_BUDGET_EXCEEDED.reset(t1)
        CONTEXT_PRESSURE.reset(t2)
    sysmsg = out[0].content
    from platform_core.agent.loop.budget import BUDGET_EXCEEDED_HINT

    # Only what stays the same between calls is in the prompt; the rest follows the conversation.
    assert sysmsg == "PROMPT\n\n[Session Memory\nnotes\n\n[nx:elided] x"
    assert out[1].content == "hi"  # history is never touched
    assert TURN_NOTE.get().endswith(BUDGET_EXCEEDED_HINT + "<PRESSURE>")
    assert len(out) == 2


def test_session_project_and_coordinator_flags(hook):
    proj = SimpleNamespace(id="p1", model="  bot-model ")
    _project(hook, proj, coordinator=True)
    tok = CURRENT_SESSION_ID.set("s1")
    try:
        hook.cfg.before_llm_call(_msgs((lt.Role.USER, "hi")))
    finally:
        CURRENT_SESSION_ID.reset(tok)
    kw = hook.calls[-1]
    assert kw["project"] is proj and kw["coordinator"] is True
    assert hook.cfg.choose_model([]) == "bot-model"


def test_plain_chat_mention_adds_consult_directive(hook):
    other = SimpleNamespace(id="p2", handle="zed", name="Zed", persona="")
    _project(hook, SimpleNamespace(id="p1", model=""))
    hook.mp.setattr(bots_mod, "session_has_team", lambda sid: False)
    hook.mp.setattr(bots_mod, "resolve_mention_targets", lambda *a, **k: [("bot", other)])
    hook.mp.setattr(bots_mod, "consult_directive_for", lambda targets: f"|CONSULT:{len(targets)}")
    tok = CURRENT_SESSION_ID.set("s1")
    try:
        out = hook.cfg.before_llm_call(_msgs((lt.Role.USER, "@zed help")))
    finally:
        CURRENT_SESSION_ID.reset(tok)
    assert out[0].content == "PROMPT|CONSULT:1"
    assert hook.calls[-1]["project"].id == "p1"


def test_plain_chat_coordinator_self_mention_filtered(hook):
    _project(hook, None, coordinator=True)
    seen = {}
    hook.mp.setattr(bots_mod, "session_has_team", lambda sid: False)
    hook.mp.setattr(
        bots_mod, "resolve_mention_targets",
        lambda *a, **k: [("coordinator", {}), ("bot", SimpleNamespace(id="x"))],
    )
    hook.mp.setattr(bots_mod, "consult_directive_for", lambda t: seen.setdefault("t", [x[0] for x in t]) and "")
    tok = CURRENT_SESSION_ID.set("s1")
    try:
        hook.cfg.before_llm_call(_msgs((lt.Role.USER, "@nico @x")))
    finally:
        CURRENT_SESSION_ID.reset(tok)
    assert seen["t"] == ["bot"]


def test_team_chat_mention_switches_persona(hook):
    other = SimpleNamespace(id="p2", model="")
    _project(hook, SimpleNamespace(id="p1", model=""), coordinator=True)
    hook.mp.setattr(bots_mod, "session_has_team", lambda sid: True)
    hook.mp.setattr(bots_mod, "resolve_mention_target", lambda *a, **k: ("bot", other))
    tok = CURRENT_SESSION_ID.set("s1")
    try:
        hook.cfg.before_llm_call(_msgs((lt.Role.USER, "@p2 hi")))
    finally:
        CURRENT_SESSION_ID.reset(tok)
    kw = hook.calls[-1]
    assert kw["project"] is other and kw["coordinator"] is False

    hook.mp.setattr(bots_mod, "resolve_mention_target", lambda *a, **k: ("coordinator", {}))
    _project(hook, SimpleNamespace(id="p1", model=""), coordinator=False)
    tok = CURRENT_SESSION_ID.set("s1")
    try:
        hook.cfg.before_llm_call(_msgs((lt.Role.USER, "@nico hi")))
    finally:
        CURRENT_SESSION_ID.reset(tok)
    kw = hook.calls[-1]
    assert kw["project"] is None and kw["coordinator"] and kw["coordinator_guest"]


def test_consult_guest_forces_guest_coordinator(hook):
    _project(hook, SimpleNamespace(id="p1", model=""))
    tok = CURRENT_SESSION_ID.set("s1")
    g = CONSULT_GUEST.set(True)
    try:
        hook.cfg.before_llm_call(_msgs((lt.Role.USER, "hi")))
    finally:
        CONSULT_GUEST.reset(g)
        CURRENT_SESSION_ID.reset(tok)
    kw = hook.calls[-1]
    assert kw["project"] is None and kw["coordinator"] and kw["coordinator_guest"]


def test_degraded_context_uses_minimal_profile(hook):
    from platform_core.agent.context import DEGRADED_CONTEXT

    t = DEGRADED_CONTEXT.set(True)
    try:
        hook.cfg.before_llm_call(_msgs((lt.Role.USER, "hi")))
    finally:
        DEGRADED_CONTEXT.reset(t)
    assert hook.calls[-1]["profile"] == "minimal"
