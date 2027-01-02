"""Error handlers (``on_error``): one stage, a scope of several, or the whole workflow."""

from __future__ import annotations

from typing import Any

import pytest

from platform_core.workflows.executor import Executor
from platform_core.workflows.model import ManifestError, load_yaml
from platform_core.workflows.store import COMPLETED, FAILED, SKIPPED, WorkflowStore


def wf(stages: str):
    return load_yaml("id: w\nstages:\n" + stages)


@pytest.fixture
def env(tmp_path):
    calls: list[tuple[str, Any]] = []
    broken: set[str] = set()

    async def handle(stage, ctx):
        calls.append((stage.id, ctx["payload"].get("error")))
        if stage.id in broken:
            raise RuntimeError(f"boom {stage.id}")
        return {"ok": stage.id}

    store = WorkflowStore(tmp_path / "w.db")
    return store, Executor(store, {"tool": handle, "gate": handle}), calls, broken


async def run(env, w, trigger=None):
    store, ex, _, _ = env
    rid = ex.start(w, "x", trigger)
    status = await ex.execute(w, rid)
    return status, rid, {k: v["status"] for k, v in store.stage_states(rid).items()}


T = "type: tool, tool: t"
FLOW = f"  - {{id: a, {T}}}\n  - {{id: b, {T}, run_after: [a]}}\n"
H = f"  - {{id: h, {T}, on_error: [a]}}\n  - {{id: after_h, {T}, run_after: [h]}}\n"


async def test_branch_is_skipped_without_errors(env):
    status, _, states = await run(env, wf(FLOW + H))
    assert status == COMPLETED
    assert states == {"a": COMPLETED, "b": COMPLETED, "h": SKIPPED, "after_h": SKIPPED}


async def test_unhandled_runs_branch_then_fails(env):
    env[3].add("a")
    status, rid, states = await run(env, wf(FLOW + H))
    assert status == FAILED
    assert states == {"a": FAILED, "h": COMPLETED, "after_h": COMPLETED}
    error = env[2][1][1]
    assert error["stage"] == "a" and error["code"] == "RuntimeError" and "boom a" in error["message"]


async def test_handled_goes_on(env):
    env[3].add("a")
    status, rid, states = await run(env, wf(FLOW + f"  - {{id: h, {T}, on_error: [a], handled: true}}\n"))
    assert status == COMPLETED
    assert states == {"a": FAILED, "b": COMPLETED, "h": COMPLETED}
    assert env[0].stage_states(rid)["a"]["output"]["handled"] is True
    # executing again does not run the branch twice nor fail the run
    before = len(env[2])
    assert await env[1].execute(wf(FLOW + f"  - {{id: h, {T}, on_error: [a], handled: true}}\n"), rid) == COMPLETED
    assert len(env[2]) == before


async def test_scope_and_catch_all(env):
    text = (FLOW + f"  - {{id: c, {T}}}\n  - {{id: scope, {T}, on_error: [a, b]}}\n"
            f"  - {{id: any, {T}, on_error: '*'}}\n")
    env[3].add("b")
    _, _, states = await run(env, wf(text))
    assert states["scope"] == COMPLETED and states["any"] == SKIPPED
    env[3].clear()
    env[3].add("c")
    _, _, states = await run(env, wf(text))
    assert states["any"] == COMPLETED and states["scope"] == SKIPPED


async def test_failing_handler_fails_the_run(env):
    env[3].update({"a", "h"})
    status, rid, states = await run(env, wf(FLOW + f"  - {{id: h, {T}, on_error: [a], handled: true}}\n"))
    assert status == FAILED and states["h"] == FAILED and "b" not in states
    assert env[0].stage_states(rid)["a"]["output"]["handled"] is False


async def test_retries_come_first(env):
    env[3].add("a")
    w = wf(f"  - {{id: a, {T}, retry: {{max_attempts: 3}}}}\n  - {{id: h, {T}, on_error: [a]}}\n")
    await run(env, w)
    assert [c[0] for c in env[2]] == ["a", "a", "a", "h"]


async def test_resume_runs_the_branch_again(env):
    env[3].add("a")
    w = wf(FLOW + H)
    _, rid, _ = await run(env, w)
    env[3].clear()
    env[1].resume(w, rid)
    assert await env[1].execute(w, rid) == COMPLETED
    states = {k: v["status"] for k, v in env[0].stage_states(rid).items()}
    assert states == {"a": COMPLETED, "b": COMPLETED, "h": SKIPPED, "after_h": SKIPPED}


async def test_resume_keeps_the_branch_of_a_handled_failure(env):
    env[3].update({"a", "b"})
    w = wf(FLOW + f"  - {{id: h, {T}, on_error: [a], handled: true}}\n")
    _, rid, _ = await run(env, w)
    env[3].clear()
    env[1].resume(w, rid)
    assert await env[1].execute(w, rid) == COMPLETED
    assert env[0].stage_states(rid)["h"]["status"] == COMPLETED


async def test_single_stage_test_does_not_handle(env):
    env[3].add("a")
    status, _, states = await run(env, wf(FLOW + H), {"test": True, "only": "a"})
    assert status == FAILED and states == {"a": FAILED}


@pytest.mark.parametrize(("extra", "message"), [
    (f"  - {{id: h, {T}, on_error: [nope]}}\n", "unknown stage"),
    (f"  - {{id: h, {T}, on_error: []}}\n", "covers no stage"),
    (f"  - {{id: h, {T}, on_error: [a], run_after: [b]}}\n", "cannot have run_after"),
    (f"  - {{id: h, {T}, on_error: [a]}}\n  - {{id: h2, {T}, on_error: [h]}}\n", "part of an error branch"),
    (f"  - {{id: h, {T}, on_error: [a]}}\n  - {{id: h2, {T}, on_error: [a]}}\n", "already has the error handler"),
    (f"  - {{id: h, {T}, on_error: '*'}}\n  - {{id: h2, {T}, on_error: '*'}}\n", "only one stage"),
    (f"  - {{id: h, {T}, on_error: [a]}}\n  - {{id: m, {T}, run_after: [b, h]}}\n", "cannot run after both"),
    ("  - {id: h, type: gate, prompt: ok, on_error: [a]}\n", "not supported in an error branch"),
    (f"  - {{id: h, {T}, handled: true}}\n", "only valid with"),
    (f"  - {{id: h, {T}, on_error: a}}\n", "must be a list"),
])
def test_validation(extra, message):
    with pytest.raises(ManifestError, match=message):
        wf(FLOW + extra)


def test_a_workflow_of_only_error_stages_is_refused():
    with pytest.raises(ManifestError, match="would do nothing"):
        wf(f"  - {{id: a, {T}, on_error: '*'}}\n  - {{id: b, {T}, run_after: [a]}}\n")
