# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""subflow stage: run another workflow inline, with cross-workflow guards."""

from __future__ import annotations

import pytest

from platform_core.workflows import ManifestError, WorkflowStore
from platform_core.workflows.service import MAX_SUBFLOW_DEPTH, WorkflowService


def wf(wid: str, stages: str, triggers: str = "[{type: manual}]") -> str:
    return f"id: {wid}\ntriggers: {triggers}\nstages:\n{stages}"


CHILD = wf("child", "  - {id: work, type: tool, tool: echo, args: {v: '${trigger.input.n}'}}\n")
PARENT = wf("parent", """  - id: call
    type: subflow
    workflow: child
    input: {n: '${trigger.input.n}'}
  - {id: after, type: tool, tool: echo, args: {got: '${payload.outputs.call.outputs.work.result}'}, run_after: [call]}
""")


@pytest.fixture
def env(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    calls: list[tuple[str, dict]] = []
    state = {"allowed": True, "fail": False}

    async def tool_call(name, args):
        calls.append((name, args))
        if state["fail"] and "v" in args:
            raise RuntimeError("child boom")
        return f"echo:{args}"

    store = WorkflowStore(tmp_path / "wf.db")
    svc = WorkflowService(store, lambda: vault, tool_call=tool_call, allowed=lambda: state["allowed"])
    yield svc, calls, state
    store.close()


async def run(svc, wid, n="7"):
    res = await svc.run(wid, {"type": "manual", "input": {"n": n}}, wait=True)
    return res, svc.store.get_run(res["run_id"])


async def test_subflow_returns_leaf_outputs_to_the_parent(env):
    svc, calls, _ = env
    svc.save("child", CHILD)
    svc.save("parent", PARENT)
    res, _run = await run(svc, "parent")
    assert res["status"] == "COMPLETED"
    out = svc.store.outputs(res["run_id"])
    assert set(out["call"]["outputs"]) == {"work"}
    assert out["call"]["run_id"] and out["call"]["outputs"]["work"]["result"].startswith("echo:")
    # the child's input reached it, and the parent used the child's output
    assert calls[0] == ("echo", {"v": "7"})
    assert "got" in calls[1][1] and "7" in calls[1][1]["got"]
    # the child run exists, is linked to the parent and did not announce itself as a flow event
    child_run = svc.store.get_run(out["call"]["run_id"])
    assert child_run["trigger"]["type"] == "subflow" and child_run["trigger"]["parent_run"] == res["run_id"]
    assert [e["kind"] for e in svc.store.pending_events()] == ["flow.completed"]  # parent's only


async def test_child_failure_fails_the_parent_stage_with_the_cause(env):
    svc, _, state = env
    svc.save("child", CHILD)
    svc.save("parent", PARENT)
    state["fail"] = True
    res, _ = await run(svc, "parent")
    assert res["status"] == "FAILED"
    err = svc.status(res["run_id"])["stages"]["call"]["error"]
    assert "child" in err and "child boom" in err


def test_save_rejects_missing_target_self_reference_and_cycles(env):
    svc, *_ = env
    with pytest.raises(ManifestError, match="does not exist"):
        svc.save("parent", PARENT)  # child not saved yet
    selfref = wf("loop", "  - {id: s, type: subflow, workflow: loop}\n")
    with pytest.raises(ManifestError, match="cycle"):
        svc.save("loop", selfref)
    svc.save("a", wf("a", "  - {id: t, type: tool, tool: echo}\n"))
    svc.save("b", wf("b", "  - {id: s, type: subflow, workflow: a}\n"))
    with pytest.raises(ManifestError, match="cycle"):  # a -> b -> a
        svc.save("a", wf("a", "  - {id: s, type: subflow, workflow: b}\n"))
    assert svc.validate(wf("a", "  - {id: s, type: subflow, workflow: b}\n"))  # dry run says the same


def test_subflow_with_a_gate_is_rejected(env):
    svc, *_ = env
    svc.save("gated", wf("gated", "  - {id: g, type: gate, prompt: ok}\n"))
    errs = svc.validate(wf("p", "  - {id: s, type: subflow, workflow: gated}\n"))
    assert any("gate" in e for e in errs)


def test_nesting_depth_limit_at_save_time(env):
    svc, *_ = env
    svc.save("w0", wf("w0", "  - {id: t, type: tool, tool: echo}\n"))
    for i in range(1, MAX_SUBFLOW_DEPTH + 1):
        svc.save(f"w{i}", wf(f"w{i}", f"  - {{id: s, type: subflow, workflow: w{i-1}}}\n"))
    top = MAX_SUBFLOW_DEPTH + 1
    errs = svc.validate(wf(f"w{top}", f"  - {{id: s, type: subflow, workflow: w{top-1}}}\n"))
    assert any("deeper" in e for e in errs)


async def test_runtime_guards_when_definitions_change_after_saving(env, tmp_path):
    svc, *_ = env
    svc.save("child", CHILD)
    svc.save("parent", PARENT)
    # edit the child behind save()'s back so it now calls the parent (a cycle) and has a gate
    vault = tmp_path / "vault" / "workflows"
    (vault / "child.yaml").write_text(wf("child", "  - {id: s, type: subflow, workflow: parent}\n"), encoding="utf-8")
    res, _ = await run(svc, "parent")
    assert res["status"] == "FAILED"
    assert "cycle" in svc.status(res["run_id"])["stages"]["call"]["error"]
    (vault / "child.yaml").write_text(wf("child", "  - {id: g, type: gate, prompt: ok}\n"), encoding="utf-8")
    res, _ = await run(svc, "parent")
    assert res["status"] == "FAILED"
    assert "gate" in svc.status(res["run_id"])["stages"]["call"]["error"]


async def test_group_permission_blocks_subflow_runs(env):
    svc, _, state = env
    svc.save("child", CHILD)
    svc.save("parent", PARENT)
    state["allowed"] = False
    with pytest.raises(PermissionError):
        await run(svc, "parent")


def test_subflow_input_must_be_a_mapping(env):
    svc, *_ = env
    errs = svc.validate(wf("p", "  - {id: s, type: subflow, workflow: x, input: [1]}\n"))
    assert any("'input' must be a mapping" in e for e in errs)
