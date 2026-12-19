# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Workflow service: vault-backed definitions, activation, webhook, cron, tool."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from platform_core.tools.workflow_tool import handle_workflow_manage_tool
from platform_core.workflows import ManifestError, WorkflowStore
from platform_core.workflows.service import WorkflowService

WF = """
id: hello
triggers:
  - {type: webhook}
  - {type: cron, schedule: "*/5 * * * *"}
stages:
  - id: echo
    type: tool
    tool: echo
    args: {msg: "got ${trigger.body.name}"}
"""


@pytest.fixture
def svc(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("NEXUS_VAULT_DIR", str(vault))
    calls: list[tuple[str, dict]] = []

    async def tool_call(name, args):
        calls.append((name, args))
        return "ok"

    store = WorkflowStore(tmp_path / "wf.db")
    s = WorkflowService(store, lambda: vault, tool_call=tool_call)
    s.calls = calls  # type: ignore[attr-defined]
    yield s
    store.close()


def test_save_refuses_invalid_and_id_mismatch(svc):
    with pytest.raises(ManifestError):
        svc.save("x", "id: x\nstages: []")
    with pytest.raises(ManifestError, match="must equal file name"):
        svc.save("other", WF)
    assert svc.list() == []


def test_save_list_get_delete_roundtrip(svc, tmp_path):
    svc.save("hello", WF)
    assert (tmp_path / "vault/workflows/hello.yaml").is_file()
    item = svc.list()[0]
    assert item["id"] == "hello" and item["valid"] and not item["enabled"]
    assert svc.get_text("hello") == WF
    svc.delete("hello")
    assert svc.list() == []


async def test_manual_run_renders_templates(svc):
    svc.save("hello", WF)
    res = await svc.run("hello", {"type": "manual", "body": {"name": "ana"}}, wait=True)
    assert res["status"] == "COMPLETED"
    assert svc.calls == [("echo", {"msg": "got ana"})]
    await svc.run("hello", {"type": "manual"}, wait=True)  # no body -> empty, no crash
    assert svc.calls[-1] == ("echo", {"msg": "got "})


async def test_webhook_requires_enabled_and_passes_body(svc):
    svc.save("hello", WF)
    assert await svc.fire_webhook("nope", {}) is None
    st = svc.set_enabled("hello", True)
    token = st["webhook_token"]
    assert token
    res = await svc.fire_webhook(token, {"name": "bia"})
    assert res and res["run_id"]
    await svc._tasks[res["run_id"]]
    assert svc.calls[-1] == ("echo", {"msg": "got bia"})
    svc.set_enabled("hello", False)
    assert await svc.fire_webhook(token, {}) is None


async def test_cron_fires_once_per_slot(svc):
    svc.save("hello", WF)
    svc.set_enabled("hello", True)
    t0 = datetime(2026, 12, 17, 10, 0, 30, tzinfo=UTC)
    assert await svc.cron_tick(t0) == ["hello"]
    assert await svc.cron_tick(t0 + timedelta(seconds=30)) == []  # same slot
    assert await svc.cron_tick(t0 + timedelta(minutes=5)) == ["hello"]


async def test_cron_skips_disabled(svc):
    svc.save("hello", WF)
    assert await svc.cron_tick(datetime(2026, 12, 17, 10, 0, tzinfo=UTC)) == []


async def test_denied_tool_fails_the_stage(svc):
    text = "id: bad\nstages:\n  - {id: s, type: tool, tool: terminal}\n"
    svc.save("bad", text)
    res = await svc.run("bad", wait=True)
    assert res["status"] == "FAILED"
    assert svc.calls == []
    assert "not allowed" in svc.status(res["run_id"])["stages"]["s"]["error"]


async def test_tool_actions_end_to_end(svc):
    getter = lambda: svc  # noqa: E731
    out = json.loads(await handle_workflow_manage_tool({"action": "validate", "yaml": "id: A\nstages: []"}, getter))
    assert not out["ok"] and out["errors"]
    out = json.loads(await handle_workflow_manage_tool({"action": "save", "id": "hello", "yaml": WF}, getter))
    assert out["ok"]
    out = json.loads(await handle_workflow_manage_tool({"action": "enable", "id": "hello"}, getter))
    assert out["enabled"] and out["webhook_path"].startswith("/webhook/")
    out = json.loads(await handle_workflow_manage_tool({"action": "run", "id": "hello"}, getter))
    await svc._tasks[out["run_id"]]
    out = json.loads(await handle_workflow_manage_tool({"action": "status", "run_id": out["run_id"]}, getter))
    assert out["status"] == "COMPLETED"
    out = json.loads(await handle_workflow_manage_tool({"action": "list"}, None))
    assert not out["ok"]


class _FakeRequest:
    def __init__(self, body: bytes) -> None:
        self._body = body

    async def body(self) -> bytes:
        return self._body


async def test_webhook_route_fallback_to_workflow(svc):
    from fastapi import HTTPException

    from platform_core.server.routes.webhook import _workflow_webhook
    from platform_core.server.workflow_wiring import set_service

    svc.save("hello", WF)
    token = svc.set_enabled("hello", True)["webhook_token"]
    set_service(svc)
    try:
        resp = await _workflow_webhook(token, _FakeRequest(b'{"name": "caio"}'))
        assert resp.status_code == 202
        run_id = json.loads(resp.body)["run_id"]
        await svc._tasks[run_id]
        assert svc.calls[-1] == ("echo", {"msg": "got caio"})
        with pytest.raises(HTTPException) as e:
            await _workflow_webhook("bad", _FakeRequest(b"{}"))
        assert e.value.status_code == 404
        with pytest.raises(HTTPException) as e:
            await _workflow_webhook(token, _FakeRequest(b"x" * (256 * 1024 + 1)))
        assert e.value.status_code == 413
    finally:
        set_service(None)
