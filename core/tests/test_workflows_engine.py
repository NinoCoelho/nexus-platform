# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Workflow engine: manifest validation, safe expressions, executor ledger."""

from __future__ import annotations

import pytest

from platform_core.workflows import Executor, GatePending, ManifestError, WorkflowStore, load_yaml
from platform_core.workflows.expr import ExprError, evaluate

BASIC = """
id: demo
stages:
  - id: fetch
    type: tool
    tool: http_call
  - id: check
    type: branch
    run_after: [fetch]
  - id: notify
    type: tool
    tool: notify_user
    run_after: [check]
    run_if: "payload.outputs.fetch.status == 200"
"""


def errs(text: str) -> list[str]:
    with pytest.raises(ManifestError) as e:
        load_yaml(text)
    return e.value.errors


def test_valid_manifest_loads():
    wf = load_yaml(BASIC)
    assert [s.id for s in wf.stages] == ["fetch", "check", "notify"]


def test_dry_run_reports_all_problems():
    bad = """
id: Bad Id
stages:
  - {id: a, type: nope}
  - {id: a, type: tool, tool: x}
  - {id: b, type: tool, tool: x, run_after: [ghost]}
  - {id: c, type: agent}
"""
    joined = " | ".join(errs(bad))
    assert "must match" in joined
    assert "unknown type 'nope'" in joined
    assert "duplicate stage id: a" in joined
    assert "unknown stage 'ghost'" in joined
    assert "agent stage needs 'goal'" in joined


def test_cycle_detected():
    t = """
id: loop
stages:
  - {id: a, type: tool, tool: x, run_after: [b]}
  - {id: b, type: tool, tool: x, run_after: [a]}
"""
    assert any("cycle" in e for e in errs(t))


def test_run_if_must_read_upstream_outputs_only():
    t = """
id: w
stages:
  - {id: a, type: tool, tool: x}
  - {id: b, type: tool, tool: x, run_if: "payload.outputs.a.ok"}
"""
    assert any("not upstream" in e for e in errs(t))


@pytest.mark.parametrize("src", ["__import__('os')", "open('x')", "payload.__class__", "[x for x in payload]", "payload.a(1)"])
def test_expressions_reject_unsafe(src):
    with pytest.raises(ExprError):
        evaluate(src, {"payload": {}})


def test_expressions_evaluate():
    env = {"payload": {"outputs": {"a": {"n": 3, "tags": ["x", "y"]}}}, "trigger": {}}
    assert evaluate("payload.outputs.a.n > 2 and 'x' in payload.outputs.a.tags", env)
    assert not evaluate("payload.outputs.missing.n > 2", env)  # missing -> falsy, no crash
    assert evaluate("len(payload.outputs.a.tags) == 2", env)


@pytest.fixture
def store(tmp_path):
    s = WorkflowStore(tmp_path / "wf.db")
    yield s
    s.close()


def make_handlers(calls, *, fail_times=0, status=200):
    state = {"n": 0}

    async def tool(stage, ctx):
        calls.append(stage.id)
        if stage.id == "fetch":
            state["n"] += 1
            if state["n"] <= fail_times:
                raise RuntimeError("boom")
            return {"status": status}
        return {"ok": True}

    async def branch(stage, ctx):
        calls.append(stage.id)
        return {}

    return {"tool": tool, "branch": branch}


async def test_happy_path_and_run_if(store):
    calls: list[str] = []
    wf = load_yaml(BASIC)
    ex = Executor(store, make_handlers(calls))
    rid = ex.start(wf, BASIC, {"type": "manual"})
    assert await ex.execute(wf, rid) == "COMPLETED"
    assert calls == ["fetch", "check", "notify"]
    assert store.outputs(rid)["fetch"] == {"status": 200}


async def test_run_if_false_skips(store):
    calls: list[str] = []
    wf = load_yaml(BASIC)
    ex = Executor(store, make_handlers(calls, status=500))
    rid = ex.start(wf, BASIC)
    assert await ex.execute(wf, rid) == "COMPLETED"
    assert "notify" not in calls
    assert store.stage_states(rid)["notify"]["status"] == "SKIPPED"


async def test_retry_then_success(store):
    calls: list[str] = []
    text = BASIC.replace("    tool: http_call\n", "    tool: http_call\n    retry: {max_attempts: 3}\n", 1)
    wf = load_yaml(text)
    ex = Executor(store, make_handlers(calls, fail_times=2))
    rid = ex.start(wf, text)
    assert await ex.execute(wf, rid) == "COMPLETED"
    assert calls.count("fetch") == 3


async def test_failure_then_resume_rearms_only_failed_and_downstream(store):
    calls: list[str] = []
    wf = load_yaml(BASIC)
    handlers = make_handlers(calls, fail_times=1)
    ex = Executor(store, handlers)
    rid = ex.start(wf, BASIC)
    assert await ex.execute(wf, rid) == "FAILED"
    assert calls == ["fetch"]
    ex.resume(wf, rid)
    assert await ex.execute(wf, rid) == "COMPLETED"
    assert calls == ["fetch", "fetch", "check", "notify"]


async def test_rollback_runs_newest_first(store):
    text = """
id: rb
stages:
  - {id: a, type: tool, tool: x, rollback: {tool: undo_a}}
  - {id: b, type: tool, tool: x, run_after: [a], rollback: {tool: undo_b}}
  - {id: c, type: tool, tool: fail, run_after: [b]}
"""
    wf = load_yaml(text)
    undone: list[str] = []

    async def tool(stage, ctx):
        if stage.config["tool"] == "fail":
            raise RuntimeError("x")
        return {}

    async def rollback(stage, ctx):
        undone.append(stage.id)

    ex = Executor(store, {"tool": tool}, rollback_handler=rollback)
    rid = ex.start(wf, text)
    assert await ex.execute(wf, rid) == "FAILED"
    assert undone == ["b", "a"]


async def test_gate_pauses_and_resume_continues_after_restart(tmp_path):
    text = """
id: g
stages:
  - {id: draft, type: tool, tool: x}
  - {id: approve, type: gate, run_after: [draft]}
  - {id: send, type: tool, tool: x, run_after: [approve], run_if: "payload.outputs.approve.ok == true"}
"""
    wf = load_yaml(text)
    calls: list[str] = []

    async def tool(stage, ctx):
        calls.append(stage.id)
        return {}

    async def gate(stage, ctx):
        raise GatePending("ok to send?", {"type": "object"})

    handlers = {"tool": tool, "gate": gate}
    db = tmp_path / "wf.db"
    s1 = WorkflowStore(db)
    ex1 = Executor(s1, handlers)
    rid = ex1.start(wf, text)
    assert await ex1.execute(wf, rid) == "PAUSED"
    s1.close()

    # "restart": new store + executor over the same file
    s2 = WorkflowStore(db)
    ex2 = Executor(s2, handlers)
    ex2.resume(wf, rid, answer={"ok": True})
    assert await ex2.execute(wf, rid) == "COMPLETED"
    assert calls == ["draft", "send"]
    s2.close()
