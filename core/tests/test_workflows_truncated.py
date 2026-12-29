# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A step that did not finish shows as failed, and is never repeated by itself."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from platform_core.agent.context import UNATTENDED
from platform_core.agent.loop.budget import configured_turn_tool_budget, effective_turn_tool_budget
from platform_core.config_schema import AgentConfig
from platform_core.server import workflow_wiring
from platform_core.server.services import background_turn
from platform_core.server.services.background_turn import TurnResult
from platform_core.workflows import ManifestError, WorkflowStore
from platform_core.workflows.service import WorkflowService

from test_workflows_wiring import _Sessions


def agent_wf(extra: str = "") -> str:
    return ("id: a\ntriggers: [{type: manual}]\nstages:\n"
            f"  - {{id: s, type: agent, goal: go, retry: {{max_attempts: 3}}{extra}}}\n")


@pytest.fixture
def make(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    store = WorkflowStore(tmp_path / "wf.db")
    turns: list[str] = []

    def build(reply: str = "done", **kw) -> WorkflowService:
        async def agent_turn(goal, ctx, **_):
            turns.append(goal)
            return {"text": reply}

        return WorkflowService(store, lambda: vault, tool_call=None, agent_turn=agent_turn, **kw)

    build.turns = turns
    yield build
    store.close()


@pytest.mark.parametrize("reply", ["FALHA: sem id", "**FALHA: nada gravado**\n\ndetalhes", "## falha - x"])
async def test_reply_with_the_fail_prefix_fails_the_run_once(make, reply):
    svc = make(reply)
    svc.save("a", agent_wf(", fail_prefix: FALHA"))
    res = await svc.run("a", {"type": "manual"}, wait=True)
    assert res["status"] == "FAILED" and len(make.turns) == 1
    failed = svc.store.stage_states(res["run_id"])["s"]
    assert failed["output"]["error_code"] == "agent_reported_failure" and failed["attempt"] == 1


@pytest.mark.parametrize("extra", ["", ", fail_prefix: FALHA"])
async def test_other_replies_complete(make, extra):
    svc = make("processado OI1/26; nenhuma FALHA")
    svc.save("a", agent_wf(extra))
    assert (await svc.run("a", {"type": "manual"}, wait=True))["status"] == "COMPLETED"


def test_save_refuses_a_placeholder_that_cannot_be_evaluated(make):
    svc = make()
    with pytest.raises(ManifestError, match="stage s: goal: invalid placeholder"):
        svc.save("a", "id: a\nstages:\n  - {id: s, type: agent, goal: 'sem ${…} aqui'}\n")
    svc.save("a", "id: a\nstages:\n  - {id: s, type: agent, goal: 'id=${trigger.event.id} custa $5'}\n")


def test_fail_prefix_is_only_for_agent_stages(make):
    with pytest.raises(ManifestError, match="fail_prefix"):
        make().save("a", "id: a\nstages:\n  - {id: s, type: tool, tool: echo, fail_prefix: X}\n")


async def test_startup_fails_runs_cut_off_by_a_restart(make):
    hold = asyncio.Event()

    async def stuck(goal, ctx, **_):
        await hold.wait()
        return "late"

    before = make()
    svc = WorkflowService(before.store, before._vault_root, tool_call=None, agent_turn=stuck)
    svc.save("a", agent_wf())
    svc.set_enabled("a", True)
    run_id = (await svc.deliver("d1", "a", "manual", {}, {"type": "manual"}))["run_id"]
    await asyncio.sleep(0)

    restarted = make("done")
    assert restarted.fail_interrupted_runs() == 1
    assert restarted.store.get_run(run_id)["status"] == "FAILED"
    assert restarted.delivery_status("d1")["error_code"] == "interrupted"
    assert make.turns == []  # nothing re-ran by itself
    assert (await restarted.retry_delivery("d1"))["state"] == "running"
    await asyncio.gather(*restarted._tasks.values())
    assert restarted.delivery_status("d1")["state"] == "ok"
    for task in svc._tasks.values():
        task.cancel()


@pytest.mark.parametrize("result", [
    TurnResult(status="done", accumulated_text="partial", tool_budget_exhausted=True),
    TurnResult(status="failed", accumulated_text="partial", limit_reached=True),
])
async def test_a_truncated_agent_turn_fails_the_stage_without_retrying(tmp_path, monkeypatch, result):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    monkeypatch.setattr("platform_core.home._ROOT", tmp_path)
    turns = []

    async def fake_turn(**kwargs):
        turns.append(kwargs)
        return result

    monkeypatch.setattr(background_turn, "run_background_turn", fake_turn)
    app = SimpleNamespace(state=SimpleNamespace())
    agent = SimpleNamespace(_loom=SimpleNamespace(_tools=None), _handlers=SimpleNamespace())
    svc = workflow_wiring.start_workflows(app, agent, _Sessions())
    try:
        svc.save("a", agent_wf())
        res = await svc.run("a", {"type": "manual"}, wait=True)
        failed = svc.store.stage_states(res["run_id"])["s"]
        assert res["status"] == "FAILED" and len(turns) == 1
        assert failed["output"]["error_code"] == "truncated" and failed["output"]["session_id"] == "s1"
        assert not failed["output"].get("block_key")  # never mistaken for an API budget block
    finally:
        await svc.stop_dispatcher()


def test_unattended_turns_get_their_own_tool_budget():
    cfg = AgentConfig()
    assert configured_turn_tool_budget(cfg) == 15_000
    token = UNATTENDED.set(True)
    try:
        assert configured_turn_tool_budget(cfg) == 80_000
        assert effective_turn_tool_budget(configured_turn_tool_budget(cfg), 180_000) == 72_000
    finally:
        UNATTENDED.reset(token)
