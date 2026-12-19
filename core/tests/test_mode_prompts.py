# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Per-turn chat-mode prompt blocks (auto / plan / execute)."""

from __future__ import annotations

from pathlib import Path

import pytest

import platform_core.vault as vault_module
from platform_core import vault_plans as vp
from platform_core.agent import prompt_builder
from platform_core.agent.chat_mode import CURRENT_MODE
from platform_core.agent.context import CURRENT_SESSION_ID
from platform_core.skills.registry import SkillRegistry


@pytest.fixture(autouse=True)
def _env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NEXUS_BUILTIN_SKILLS_DIR", str(tmp_path / "bundled"))
    monkeypatch.setattr(prompt_builder, "_migrated", True)
    monkeypatch.setattr(prompt_builder, "_time_location_block", lambda: "time")
    global _skills_dir
    _skills_dir = tmp_path / "skills"
    _skills_dir.mkdir()
    root = tmp_path / "vault"
    root.mkdir()
    monkeypatch.setattr(vault_module, "_VAULT_ROOT", root)
    tok = CURRENT_SESSION_ID.set("sess-m")
    yield
    CURRENT_SESSION_ID.reset(tok)


_skills_dir = None


def _prompt(mode: str | None, profile: str = "full") -> str:
    tok = CURRENT_MODE.set(mode) if mode is not None else None
    try:
        return prompt_builder.build_system_prompt(
            SkillRegistry(_skills_dir), profile=profile, language="en"
        )
    finally:
        if tok is not None:
            CURRENT_MODE.reset(tok)


def test_auto_identical_to_baseline():
    base = _prompt(None)
    assert _prompt("auto") == base
    assert _prompt("bogus") == base
    assert "## Mode:" not in base


def test_plan_block():
    p = _prompt("plan")
    assert "## Mode: PLAN" in p
    for kw in ("`plan`", "action=create", "irreversible", "gate=user", "exit_check",
               "~7 steps", "3 steps or fewer", "approve", "`ask_user`"):
        assert kw in p
    assert len(_prompt("plan", "minimal")) < len(p)
    assert "## Mode: PLAN" in _prompt("plan", "minimal")


@pytest.mark.parametrize("profile", ["full", "minimal"])
def test_plan_block_dead_end_guidance(profile):
    p = _prompt("plan", profile)
    assert "Shift+Tab" not in p
    assert "Execute" in p
    assert "does NOT change the mode" in p
    assert "Never retry" in p
    assert "turn off plan mode" in p


@pytest.mark.parametrize("profile", ["full", "minimal"])
def test_plan_block_revision_with_active_draft(profile):
    assert "REVISION" not in _prompt("plan", profile)  # no plan yet
    path, plan = vp.create_plan("Rev me", "c", [{"name": "P", "steps": ["a"]}], "sess-m")
    p = _prompt("plan", profile)
    assert "REVISION" in p and path in p and "action=revise" in p
    vp.set_status(plan, "abandoned")
    vp.write_plan(path, plan)
    assert "REVISION" not in _prompt("plan", profile)  # cancelled => new plan next


def test_execute_with_plan():
    path, _ = vp.create_plan(
        "Ship thing",
        "ctx",
        [
            {"name": "Discover", "gate": "auto", "steps": ["look a", "look b"], "exit_check": "known"},
            {"name": "Act", "gate": "user", "steps": ["do c"], "exit_check": "done"},
        ],
        "sess-m",
    )
    p = _prompt("execute")
    assert "## Mode: EXECUTE" in p
    assert "Ship thing" in p
    assert "Current phase 1/2: Discover (gate=auto)" in p
    assert "[1.1] look a" in p and "[1.2] look b" in p
    assert "[2.1]" not in p
    assert "Exit check: known" in p
    assert "update_step" in p and "advance_phase" in p
    # progress is reflected, done phase summarised
    plan = vp.read_plan(path)
    vp.update_step(plan, "1.1", "done")
    vp.update_step(plan, "1.2", "done")
    vp.approve_phase(plan, "r-test")
    vp.advance_phase(plan)
    vp.write_plan(path, plan)
    p2 = _prompt("execute")
    assert "Done phases: 1 Discover" in p2
    assert "Current phase 2/2: Act (gate=user)" in p2
    assert "[1.1]" not in p2


def test_execute_without_plan():
    p = _prompt("execute")
    assert "no active plan" in p
    assert "first sentence" in p
