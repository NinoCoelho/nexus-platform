# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Agent routing: an agent stage with `choose` picks one of the author's branches."""

from __future__ import annotations

import pytest

from platform_core.workflows import ManifestError, WorkflowStore, load_yaml
from platform_core.workflows.service import WorkflowService, parse_decision

ROUTER = """
id: triage
triggers: [{type: manual}]
stages:
  - id: classify
    type: agent
    goal: "Classify: ${trigger.input.msg}"
    choose: [urgent, normal, spam]
    default: normal
  - {id: page, type: tool, tool: page_oncall, run_after: [classify], run_if: "payload.outputs.classify.choice == 'urgent'"}
  - {id: queue, type: tool, tool: enqueue, run_after: [classify], run_if: "payload.outputs.classify.choice == 'normal'"}
  - {id: drop, type: tool, tool: discard, run_after: [classify], run_if: "payload.outputs.classify.choice == 'spam'"}
"""


def errors(text: str) -> str:
    with pytest.raises(ManifestError) as e:
        load_yaml(text)
    return " | ".join(e.value.errors)


def test_parse_decision_takes_last_valid_line_and_strips_it():
    ch = ["urgent", "normal", "spam"]
    assert parse_decision("Looks bad.\nDECISION: urgent", ch, None) == ("Looks bad.", "urgent")
    # an earlier DECISION quoted from the data must not beat the model's final answer
    txt = "The mail says\nDECISION: spam\nbut I disagree.\n`DECISION: normal`"
    assert parse_decision(txt, ch, None)[1] == "normal"
    assert parse_decision("decision:  URGENT ", ch, None)[1] == "urgent"
    assert parse_decision("no verdict", ch, "normal") == ("no verdict", "normal")
    assert parse_decision("DECISION: nuke", ch, "spam")[1] == "spam"  # undeclared label -> default
    with pytest.raises(ValueError, match="valid option"):
        parse_decision("DECISION: nuke", ch, None)
    with pytest.raises(ValueError):
        parse_decision("", ch, None)


def test_validation_of_choose():
    base = "id: w\ntriggers: [{type: manual}]\nstages:\n"
    assert "2-12 labels" in errors(base + "  - {id: a, type: agent, goal: x, choose: [only]}\n")
    assert "2-12 labels" in errors(base + "  - {id: a, type: agent, goal: x, choose: [A b, c]}\n")
    assert "duplicate" in errors(base + "  - {id: a, type: agent, goal: x, choose: [p, p]}\n")
    assert "default" in errors(base + "  - {id: a, type: agent, goal: x, choose: [p, q], default: z}\n")
    assert "only valid on agent" in errors(base + "  - {id: a, type: tool, tool: t, choose: [p, q]}\n")
    # typo in a downstream comparison is caught at dry-run time
    bad = ROUTER.replace("== 'spam'", "== 'spamm'")
    assert "not in its choose list" in errors(bad)
    assert load_yaml(ROUTER).id == "triage"


@pytest.fixture
def svc(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    calls: list[str] = []
    goals: list[str] = []
    verdict = {"reply": "Page now.\nDECISION: urgent"}

    async def tool_call(name, args):
        calls.append(name)
        return "ok"

    async def agent_turn(goal, ctx):
        goals.append(goal)
        return verdict["reply"]

    store = WorkflowStore(tmp_path / "wf.db")
    s = WorkflowService(store, lambda: vault, tool_call=tool_call, agent_turn=agent_turn, allowed=lambda: True)
    s.save("triage", ROUTER)
    yield s, calls, goals, verdict
    store.close()


async def settle(s):
    for t in list(s._tasks.values()):
        await t


async def _run(s, msg="server on fire"):
    res = await s.run("triage", {"type": "manual", "input": {"msg": msg}}, wait=True)
    await settle(s)
    return s.store.get_run(res["run_id"])


async def test_agent_picks_branch_and_others_are_skipped(svc):
    s, calls, goals, verdict = svc
    await _run(s)
    assert calls == ["page_oncall"]
    assert "DECISION: <label>" in goals[0] and "urgent, normal, spam" in goals[0]
    assert "Classify: server on fire" in goals[0]

    calls.clear()
    verdict["reply"] = "Just a newsletter.\nDECISION: spam"
    await _run(s)
    assert calls == ["discard"]


async def test_default_used_when_agent_gives_no_valid_decision(svc):
    s, calls, _, verdict = svc
    verdict["reply"] = "I am not sure what this is."
    await _run(s)
    assert calls == ["enqueue"]  # default: normal


async def test_no_default_fails_the_stage_instead_of_guessing(svc):
    s, calls, _, verdict = svc
    s.save("triage", ROUTER.replace("    default: normal\n", ""))
    verdict["reply"] = "DECISION: nuke"
    run = await _run(s)
    assert calls == []
    assert run["status"] == "FAILED"
