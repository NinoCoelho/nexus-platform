# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The ``plan`` agent tool against a temporary vault."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import platform_core.vault as vault_module
from platform_core import vault_plans as vp
from platform_core.agent.context import CURRENT_SESSION_ID
from platform_core.tools.plan_tool import PLAN_TOOL, handle_plan_tool


@pytest.fixture(autouse=True)
def _vault_tmp(tmp_path: Path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    monkeypatch.setattr(vault_module, "_VAULT_ROOT", root)
    return root


@pytest.fixture(autouse=True)
def _session():
    tok = CURRENT_SESSION_ID.set("sess-a")
    yield
    CURRENT_SESSION_ID.reset(tok)


PHASES = [
    {"name": "Discover", "gate": "auto", "steps": ["a", "b"], "exit_check": "known"},
    {"name": "Act", "gate": "user", "steps": ["c"], "exit_check": "done"},
]


def call(**kw):
    return json.loads(handle_plan_tool(kw))


def make(**kw):
    out = call(action="create", title="Rotate Keys", context="why", phases=PHASES, **kw)
    assert out["ok"], out
    return out["path"]


def test_schema_actions():
    enum = PLAN_TOOL.parameters["properties"]["action"]["enum"]
    assert enum == ["create", "revise", "update_step", "advance_phase", "approve_phase", "set_status", "get_active", "get"]
    assert PLAN_TOOL.name == "plan"


def test_revise_rewrites_same_draft_file():
    path = make()
    out = call(action="revise", title="Rotate Keys v2", phases=[{"name": "Only", "gate": "auto", "steps": ["x"]}])
    assert out["ok"] and out["path"] == path  # defaults to the active plan, same path
    plan = vp.read_plan(path)
    assert plan.title == "Rotate Keys v2" and plan.status == "draft"
    assert [p.name for p in plan.phases] == ["Only"] and plan.context == "why"
    assert plan.log[-1].endswith("plan revised") and "plan created" in plan.log[0]
    assert vp.list_plan_paths() == [path]  # no new file
    assert call(action="revise", path=path, context="new ctx")["ok"]
    assert vp.read_plan(path).context == "new ctx"
    assert not call(action="revise", path=path)["ok"]  # nothing to revise


def test_revise_refuses_non_draft():
    path = make()
    assert call(action="set_status", status="approved")["ok"]
    out = call(action="revise", path=path, title="nope")
    assert not out["ok"] and "only a draft can be revised" in out["error"]
    assert vp.read_plan(path).title == "Rotate Keys"


def test_create_writes_file():
    path = make()
    assert path.startswith("plans/") and path.endswith("-rotate-keys.md")
    text = vault_module.read_file(path)["content"]
    assert "session_id: sess-a" in text and "status: draft" in text
    assert "<!-- nx:phase=2 gate=user -->" in text and "<!-- nx:step=1.2 -->" in text
    assert "plan created" in text.split("## Log")[1]
    # same title again -> distinct file
    assert make() != path


def test_update_step_logs_and_auto_executing():
    path = make()
    assert call(action="set_status", status="approved")["ok"]
    out = call(action="update_step", step="1.1", status="done", note="4 devices")
    assert out["ok"] and out["plan"]["status"] == "executing"
    assert call(action="update_step", step="1.2", status="skipped")["ok"]
    assert call(action="update_step", step="1.2", status="failed", note="boom")["ok"]
    plan = vp.read_plan(path)
    assert [s.status for s in plan.phases[0].steps] == ["done", "failed"]
    log = "\n".join(plan.log)
    assert "step 1.1 done: 4 devices" in log and "step 1.2 skipped" in log and "step 1.2 failed: boom" in log
    assert all(line.startswith("- 20") for line in plan.log)


def test_update_step_errors():
    make()
    assert not call(action="update_step", step="9.9", status="done")["ok"]
    assert not call(action="update_step", status="done")["ok"]
    assert not call(action="update_step", step="1.1", status="bogus")["ok"]


def _approved(path, n):
    plan = vp.read_plan(path)
    plan.approved_phase = n
    return plan


def test_advance_phase_guard_and_done():
    path = make()
    out = call(action="advance_phase")
    assert not out["ok"] and "1.1" in out["error"] and "1.2" in out["error"]
    assert vp.read_plan(path).current_phase == 1
    call(action="update_step", step="1.1", status="done")
    call(action="update_step", step="1.2", status="skipped")
    # phase 2 has gate=user: refused without a recorded approval (force too)
    assert not call(action="advance_phase")["ok"]
    assert not call(action="advance_phase", force=True)["ok"]
    vp.write_plan(path, _approved(path, 2))
    out = call(action="advance_phase")
    assert out["ok"] and out["current_phase"] == 2 and out["gate"] == "user"
    assert out["plan"]["status"] == "executing"
    # force past the open step of the last phase -> done
    out = call(action="advance_phase", force=True)
    assert out["ok"] and out["done"] and out["plan"]["status"] == "done"
    assert "plan done" in vp.read_plan(path).log[-1]


def test_set_status_validates_and_logs():
    path = make()
    assert not call(action="set_status", status="nope")["ok"]
    assert call(action="set_status", status="abandoned", note="changed mind")["ok"]
    assert "status draft -> abandoned: changed mind" in vp.read_plan(path).log[-1]


def test_get_and_get_active_per_session():
    path = make()
    assert call(action="get_active")["path"] == path
    assert call(action="get", path=path)["plan"]["title"] == "Rotate Keys"
    assert call(action="get", path=Path(path).stem)["path"] == path  # by id
    assert not call(action="get")["ok"]

    tok = CURRENT_SESSION_ID.set("sess-b")
    try:
        assert call(action="get_active")["plan"] is None
        assert not call(action="update_step", step="1.1", status="done")["ok"]
        other = make()
        assert call(action="get_active")["path"] == other
    finally:
        CURRENT_SESSION_ID.reset(tok)
    assert call(action="get_active")["path"] == path

    call(action="set_status", status="done")
    assert call(action="get_active")["plan"] is None


def test_get_active_prefers_most_recent():
    first = make()
    second = make()
    assert second != first
    assert call(action="get_active")["path"] == second


def test_unknown_action_and_hand_edited_file_still_works():
    assert not call(action="nope")["ok"]
    path = make()
    text = vault_module.read_file(path)["content"].replace("- [ ] a  <!-- nx:step=1.1 -->", "- [ ] a")
    vault_module.write_file(path, text + "\nTrailing prose\n")
    assert call(action="update_step", step="1.1", status="done")["ok"]
    assert "Trailing prose" in vault_module.read_file(path)["content"]
