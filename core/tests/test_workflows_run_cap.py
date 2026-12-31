"""Background runs per worker are capped; subflows and test runs are not."""

from __future__ import annotations

import asyncio

import pytest

from platform_core.workflows.service import WorkflowService
from platform_core.workflows.store import WorkflowStore

WF = """
id: hello
name: Hello
triggers: [{type: manual}]
stages:
  - {id: a, type: tool, tool: t}
"""

PARENT = """
id: parent
name: Parent
triggers: [{type: manual}]
stages:
  - {id: child, type: subflow, workflow: hello}
"""


@pytest.fixture
def make(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    state = {"running": 0, "peak": 0, "calls": 0}
    gate = asyncio.Event()

    async def tool_call(name, args):
        state["calls"] += 1
        state["running"] += 1
        state["peak"] = max(state["peak"], state["running"])
        await gate.wait()
        state["running"] -= 1
        return "ok"

    def build(cap: int) -> WorkflowService:
        svc = WorkflowService(
            WorkflowStore(tmp_path / "workflows.db"), lambda: vault,
            tool_call=tool_call, max_concurrent_runs=cap,
        )
        svc.save("hello", WF)
        return svc

    return build, state, gate


async def _drain(svc: WorkflowService) -> None:
    async with asyncio.timeout(5):
        while svc._tasks:
            await asyncio.sleep(0.01)


async def test_runs_beyond_the_cap_wait(make):
    build, state, gate = make
    svc = build(2)
    ids = [(await svc.run("hello"))["run_id"] for _ in range(5)]
    await asyncio.sleep(0.05)
    assert svc.load_stats() == {"active": 2, "queued": 3}
    gate.set()
    await _drain(svc)
    assert state["peak"] == 2
    assert [svc.status(i)["status"] for i in ids] == ["COMPLETED"] * 5


async def test_a_subflow_does_not_wait_for_its_parents_slot(make):
    build, _, gate = make
    svc = build(1)
    svc.save("parent", PARENT)
    gate.set()
    run = await svc.run("parent")
    await _drain(svc)
    assert svc.status(run["run_id"])["status"] == "COMPLETED"


async def test_a_test_run_does_not_queue(make):
    build, state, gate = make
    svc = build(1)
    await svc.run("hello")
    await svc.run("hello", test=True)
    await asyncio.sleep(0.05)
    assert state["running"] == 2
    gate.set()
    await _drain(svc)


async def test_queued_runs_start_again_after_a_restart(make):
    build, state, gate = make
    old = build(1)
    first = (await old.run("hello"))["run_id"]
    second = (await old.run("hello"))["run_id"]
    await asyncio.sleep(0.05)
    for task in list(old._tasks.values()):
        task.cancel()
    await asyncio.sleep(0.05)

    new = build(1)
    assert new.fail_interrupted_runs() == 1  # only the one that had started
    gate.set()
    new.start_dispatcher()
    await asyncio.sleep(0.05)
    await _drain(new)
    assert new.status(first)["status"] == "FAILED"
    assert new.status(second)["status"] == "COMPLETED"
    new._dispatcher.cancel()
