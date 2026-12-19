# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Stage `pin` (canned outputs in test runs) and single-stage isolated test runs."""

from __future__ import annotations

import pytest

from platform_core.workflows import ManifestError, WorkflowStore
from platform_core.workflows.service import WorkflowService

WF = """
id: pinner
triggers: [{type: manual}]
stages:
  - id: a
    type: tool
    tool: first
    args: {msg: "real"}
    pin: {msg: canned, n: 2}
  - id: b
    type: tool
    run_after: [a]
    tool: second
    args: {got: "${payload.outputs.a.msg}"}
  - id: c
    type: tool
    run_after: [b]
    tool: third
"""

GATE_WF = """
id: gated
triggers: [{type: manual}]
stages:
  - {id: ok, type: gate, prompt: "go?"}
"""


@pytest.fixture
def svc(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    calls: list[tuple[str, dict]] = []
    gates: list[dict] = []

    async def tool_call(name, args):
        calls.append((name, args))
        return "ok"

    async def on_gate(info):
        gates.append(info)

    store = WorkflowStore(tmp_path / "wf.db")
    s = WorkflowService(store, lambda: vault, tool_call=tool_call, on_gate=on_gate)
    s.calls = calls  # type: ignore[attr-defined]
    s.gates = gates  # type: ignore[attr-defined]
    yield s
    store.close()


async def test_pin_used_in_test_run_and_ignored_in_real_run(svc):
    svc.save("pinner", WF)
    r = await svc.run("pinner", wait=True, test=True)
    assert r["status"] == "COMPLETED"
    # `a` never executed: its pin became its output and `b` rendered against it; `c` runs normally.
    assert svc.calls == [("second", {"got": "canned"}), ("third", {})]
    states = svc.store.stage_states(r["run_id"])
    assert states["a"]["status"] == "COMPLETED"
    assert states["a"]["output"] == {"msg": "canned", "n": 2}

    svc.calls.clear()
    r2 = await svc.run("pinner", wait=True)
    assert r2["status"] == "COMPLETED"
    assert svc.calls == [("first", {"msg": "real"}), ("second", {"got": None}), ("third", {})]
    # and the pinned stage really ran (its pin was ignored in a real run)
    states = svc.store.stage_states(r2["run_id"])
    assert states["a"]["output"] == {"result": "ok"}


async def test_run_stage_executes_only_the_target(svc):
    svc.save("pinner", WF)
    r = await svc.run_stage("pinner", "b", {"input": {}}, wait=True)
    assert r["status"] == "COMPLETED"
    assert svc.calls == [("second", {"got": "canned"})]  # upstream output came from a's pin
    states = svc.store.stage_states(r["run_id"])
    assert set(states) == {"a", "b"}  # a pre-seeded from its pin; c has no events
    assert states["a"]["output"] == {"msg": "canned", "n": 2}


async def test_run_stage_without_pin_has_empty_upstream(svc):
    svc.save("pinner", WF)
    r = await svc.run_stage("pinner", "c", wait=True)
    assert r["status"] == "COMPLETED"
    assert svc.calls == [("third", {})]


async def test_run_stage_unknown_stage(svc):
    svc.save("pinner", WF)
    with pytest.raises(KeyError):
        await svc.run_stage("pinner", "nope", wait=True)


async def test_test_runs_emit_no_flow_events_and_no_gate_push(svc, monkeypatch):
    svc.save("pinner", WF)
    svc.save("gated", GATE_WF)
    enqueued: list[tuple[str, dict]] = []
    monkeypatch.setattr(svc.store, "enqueue_event", lambda kind, payload, **kw: enqueued.append((kind, payload)) or None)
    await svc.run("pinner", wait=True, test=True)
    await svc.run_stage("gated", "ok", wait=True)
    assert enqueued == []
    assert svc.gates == []  # a paused gate in a test run must not push a notification

    await svc.run("gated", wait=True)
    assert len(svc.gates) == 1  # real runs still notify


def test_pin_must_be_a_mapping(svc):
    with pytest.raises(ManifestError, match="'pin' must be a mapping"):
        svc.save("pinner", WF.replace("pin: {msg: canned, n: 2}", "pin: nope"))


CHAIN_WF = """
id: chain
triggers: [{type: manual}]
stages:
  - id: a
    type: tool
    tool: first
    args: {who: "${trigger.input.name}"}
  - id: b
    type: tool
    run_after: [a]
    tool: second
    args: {got: "${payload.outputs.a.result}", who: "${trigger.input.name}"}
"""


async def test_run_trigger_records_trigger_only(svc):
    svc.save("chain", CHAIN_WF)
    r = await svc.run_trigger("chain", {"input": {"name": "ana"}}, wait=True)
    assert r["status"] == "COMPLETED"
    assert svc.calls == []
    assert svc.store.stage_states(r["run_id"]) == {}
    assert svc.status(r["run_id"], outputs=True)["trigger"]["input"] == {"name": "ana"}


async def test_chain_with_from_run_uses_real_upstream_output(svc):
    svc.save("chain", CHAIN_WF)
    t = await svc.run_trigger("chain", {"input": {"name": "ana"}}, wait=True)
    a = await svc.run_stage("chain", "a", from_run=t["run_id"], wait=True)
    assert svc.calls == [("first", {"who": "ana"})]
    b = await svc.run_stage("chain", "b", from_run=a["run_id"], wait=True)
    assert svc.calls[-1] == ("second", {"got": "ok", "who": "ana"})
    st = svc.status(b["run_id"], outputs=True)
    assert st["stages"]["a"]["status"] == "COMPLETED" and st["stages"]["b"]["status"] == "COMPLETED"
    assert "seed" not in st["trigger"]


async def test_from_run_explicit_body_overrides(svc):
    svc.save("chain", CHAIN_WF)
    t = await svc.run_trigger("chain", {"input": {"name": "ana"}}, wait=True)
    await svc.run_stage("chain", "a", {"input": {"name": "bia"}}, from_run=t["run_id"], wait=True)
    assert svc.calls == [("first", {"who": "bia"})]


async def test_from_run_of_other_workflow_rejected(svc):
    svc.save("chain", CHAIN_WF)
    svc.save("gated", GATE_WF)
    other = await svc.run_trigger("gated", wait=True)
    with pytest.raises(ValueError):
        await svc.run_stage("chain", "a", from_run=other["run_id"], wait=True)
    with pytest.raises(ValueError):
        await svc.run_stage("chain", "a", from_run="nope", wait=True)


async def test_pins_still_used_without_seed_and_seed_wins_over_pin(svc):
    svc.save("pinner", WF)
    r = await svc.run_stage("pinner", "b", wait=True, trigger={"seed": {"a": {"msg": "real"}}})
    assert svc.calls == [("second", {"got": "real"})]
    svc.calls.clear()
    await svc.run_stage("pinner", "b", wait=True)
    assert svc.calls == [("second", {"got": "canned"})]
