"""When a data-changing call runs without a card: YOLO, "yes to all", workflows."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from platform_core.agent.context import CURRENT_SESSION_ID, UNATTENDED
from platform_core.connections import approval_grants as grants
from platform_core.connections import openapi_adapter as oa
from platform_core.workflows.service import APPROVAL_WORKFLOW


class Approver:
    def __init__(self, answer: str = "No") -> None:
        self.answer, self.cards, self.auto = answer, [], []

    async def invoke(self, args):
        self.cards.append(args)
        await asyncio.sleep(0)
        return SimpleNamespace(answer=self.answer, timed_out=False)

    def record_auto(self, prompt, reason):
        self.auto.append(reason)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(grants, "_grants", {})
    monkeypatch.setattr(grants, "_yolo", None)
    monkeypatch.setattr(grants, "_workflow_auto", None)
    monkeypatch.setattr(oa.i18n, "current_language", lambda: "en")
    token = CURRENT_SESSION_ID.set("s1")
    yield
    CURRENT_SESSION_ID.reset(token)


def _approver(monkeypatch, answer="No"):
    fake = Approver(answer)
    monkeypatch.setattr(oa, "_APPROVER", fake)
    return fake


def _settings(chat: bool, scheduled: bool):
    grants.set_yolo(lambda u=None: scheduled if (UNATTENDED.get() if u is None else u) else chat)


@pytest.mark.asyncio
async def test_yolo_skips_the_card(monkeypatch):
    fake = _approver(monkeypatch)
    _settings(chat=True, scheduled=False)
    assert await oa.request_approval("x") is None
    assert fake.cards == [] and fake.auto == ["yolo"]
    token = UNATTENDED.set(True)  # the chat switch never covers unattended turns
    try:
        assert await oa.request_approval("x") is not None
    finally:
        UNATTENDED.reset(token)


@pytest.mark.asyncio
async def test_yes_no_and_yes_to_all(monkeypatch):
    fake = _approver(monkeypatch, "Yes")
    assert await oa.request_approval("x") is None and grants.remaining("s1") == 0
    fake.answer = "No"
    assert "declined" in await oa.request_approval("x")
    fake.answer = "Yes to all (30 min)"
    assert await oa.request_approval("x") is None
    assert fake.cards[-1]["choices"] == ["Yes", "Yes to all (30 min)", "No"]
    shown = len(fake.cards)
    assert await oa.request_approval("another") is None and len(fake.cards) == shown
    assert 0 < grants.remaining("s1") <= grants.GRANT_TTL_S + 1
    token = CURRENT_SESSION_ID.set("s2")  # another conversation still asks
    try:
        fake.answer = "No"
        assert await oa.request_approval("x") is not None
    finally:
        CURRENT_SESSION_ID.reset(token)
    grants.revoke("s1")
    assert await oa.request_approval("x") is not None


@pytest.mark.asyncio
async def test_grant_expires(monkeypatch):
    _approver(monkeypatch)
    grants.grant("s1", ttl_s=-1)
    assert await oa.request_approval("x") is not None


@pytest.mark.asyncio
async def test_parallel_calls_show_one_card(monkeypatch):
    fake = _approver(monkeypatch, "Yes to all (30 min)")
    assert await asyncio.gather(*(oa.request_approval(f"mkdir {i}") for i in range(4))) == [None] * 4
    assert len(fake.cards) == 1


@pytest.mark.asyncio
async def test_workflow_never_asks(monkeypatch):
    fake = _approver(monkeypatch, "Yes")
    _settings(chat=True, scheduled=False)
    grants.grant("s1")  # neither the chat switch nor a chat grant reaches a workflow
    token = APPROVAL_WORKFLOW.set("wf")
    try:
        assert "Automatic execution" in await oa.request_approval("x")
        grants.set_workflow_auto(lambda wid: wid == "wf")
        assert await oa.request_approval("x") is None
        grants.set_workflow_auto(None)
        _settings(chat=False, scheduled=True)
        assert await oa.request_approval("x") is None
    finally:
        APPROVAL_WORKFLOW.reset(token)
    assert fake.cards == []


@pytest.fixture
def svc(tmp_path, monkeypatch):
    from platform_core.workflows.service import WorkflowService
    from platform_core.workflows.store import WorkflowStore

    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))

    async def tool_call(name, args):
        refusal = await oa.request_approval(f"CREATE {args['action']}")
        return json.dumps({"ok": refusal is None, "error": refusal})

    service = WorkflowService(WorkflowStore(tmp_path / "wf.db"), lambda: vault, tool_call=tool_call)
    grants.set_workflow_auto(service.auto_approved)
    grants.register_read_actions("m365_sharepoint", {"list"})
    return service


def _yaml(wid: str, stages: str) -> str:
    return f"id: {wid}\nversion: 1\nstages:\n{stages}"


MKDIR = "  - {id: mk, type: tool, tool: m365_sharepoint, args: {action: mkdir}}\n"
READ = "  - {id: ls, type: tool, tool: m365_sharepoint, args: {action: list}}\n"


@pytest.mark.asyncio
async def test_workflow_write_runs_only_with_the_switch(svc, monkeypatch):
    _approver(monkeypatch)
    svc.save("w", _yaml("w", MKDIR + READ))
    assert svc.write_summary("w") == [{"stage": "mk", "kind": "write", "what": "m365_sharepoint mkdir"}]
    res = await svc.run("w", wait=True)
    assert svc.status(res["run_id"])["status"] == "FAILED"
    svc.set_auto_approve("w", True)
    res = await svc.run("w", wait=True)
    assert svc.status(res["run_id"])["status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_subflow_runs_under_the_callers_switch(svc, monkeypatch):
    _approver(monkeypatch)
    svc.save("child", _yaml("child", MKDIR))
    svc.save("parent", _yaml("parent", "  - {id: sub, type: subflow, workflow: child}\n"))
    assert [w["stage"] for w in svc.write_summary("parent")] == ["sub/mk"]
    svc.set_auto_approve("parent", True)
    res = await svc.run("parent", wait=True)
    assert svc.status(res["run_id"])["status"] == "COMPLETED"


def test_a_new_workflow_does_not_inherit_the_switch(svc):
    svc.save("w", _yaml("w", MKDIR))
    svc.set_auto_approve("w", True)
    svc.save("w", _yaml("w", READ))
    assert svc.auto_approved("w")  # editing keeps it
    (svc._path("w")).unlink()  # removed outside svc.delete
    svc.save("w", _yaml("w", MKDIR))
    assert not svc.auto_approved("w")


@pytest.mark.asyncio
async def test_agent_tool_asks_the_human_even_with_chat_yolo(svc, monkeypatch):
    from platform_core.tools import workflow_tool as wt

    fake = _approver(monkeypatch, "Yes")
    _settings(chat=True, scheduled=False)
    monkeypatch.setattr(wt, "_declined", set())
    out = json.loads(await wt.handle_workflow_manage_tool(
        {"action": "save", "id": "w", "yaml": _yaml("w", MKDIR)}, lambda: svc))
    assert out["auto_execution"] == "on" and len(fake.cards) == 1 and svc.auto_approved("w")

    fake.answer = "No"
    for _ in range(2):
        out = json.loads(await wt.handle_workflow_manage_tool(
            {"action": "save", "id": "x", "yaml": _yaml("x", MKDIR)}, lambda: svc))
    assert out["auto_execution"].startswith("off") and len(fake.cards) == 2 and not svc.auto_approved("x")
