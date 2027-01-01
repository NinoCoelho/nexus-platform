"""``python`` stage: validation, approval, and what reaches the runner."""

from __future__ import annotations

import pytest

from platform_core.connections import approval_grants
from platform_core.workflows.model import ManifestError, load_yaml
from platform_core.workflows.service import build_handlers
from platform_core.workflows.executor import StageError


def _yaml(stage: str) -> str:
    return f"id: w\nversion: 1\nstages:\n  - id: s\n    type: python\n{stage}"


@pytest.fixture(autouse=True)
def _no_approval():
    approval_grants.set_yolo(None)
    approval_grants.set_workflow_auto(None)
    yield
    approval_grants.set_yolo(None)
    approval_grants.set_workflow_auto(None)


@pytest.mark.parametrize("stage", [
    "    code: 'result = 1'\n",
    "    file: scripts/a.py\n    input: {a: 1}\n    timeout_seconds: 10\n",
])
def test_valid_manifest(stage):
    assert load_yaml(_yaml(stage)).stages[0].type == "python"


@pytest.mark.parametrize("stage,needle", [
    ("    input: {}\n", "exactly one"),
    ("    code: 'result = 1'\n    file: a.py\n", "exactly one"),
    ("    code: 'def ('\n", "code:"),
    ("    file: /etc/x.py\n", "relative"),
    ("    file: ../x.py\n", "relative"),
    ("    file: Shared/team/x.py\n", "shared"),
    ("    file: notes.md\n", ".py"),
    ("    code: 'result = 1'\n    input: [1]\n", "mapping"),
    ("    code: 'result = 1'\n    timeout_seconds: 0\n", "timeout_seconds"),
])
def test_invalid_manifest(stage, needle):
    with pytest.raises(ManifestError) as err:
        load_yaml(_yaml(stage))
    assert needle in str(err.value)


async def _run(stage_yaml: str, calls: list, ctx: dict | None = None):
    async def runner(request):
        calls.append(request)
        return {"result": 1, "stdout": ""}

    handler = build_handlers(None, None, python_run=runner)["python"]
    base = {"workflow_id": "w", "depth": 0, "trigger": {}, "payload": {"outputs": {"a": {"result": "x"}}}}
    return await handler(load_yaml(_yaml(stage_yaml)).stages[0], ctx or base)


async def test_without_approval_the_runner_is_never_called():
    calls: list = []
    with pytest.raises(StageError) as err:
        await _run("    code: 'result = 1'\n", calls)
    assert not calls and err.value.retryable is False


async def test_scheduled_yolo_runs():
    approval_grants.set_yolo(lambda unattended=None: True)
    calls: list = []
    assert (await _run("    code: 'result = 1'\n", calls))["result"] == 1


async def test_automatic_execution_of_the_calling_workflow_covers_a_subflow():
    approval_grants.set_workflow_auto(lambda wid: wid == "parent")
    calls: list = []
    ctx = {"workflow_id": "w", "depth": 1, "trigger": {"chain": ["parent", "w"]}, "payload": {"outputs": {}}}
    await _run("    code: 'result = 1'\n", calls, ctx)
    assert calls


async def test_code_is_never_rendered_and_input_is(monkeypatch):
    approval_grants.set_workflow_auto(lambda wid: True)
    monkeypatch.setenv("TOKEN", "secret-value")
    calls: list = []
    await _run(
        "    code: 'result = \"${payload.outputs.a.result} $TOKEN\"'\n"
        "    input: {v: '${payload.outputs.a.result}', t: '$TOKEN'}\n", calls,
    )
    assert calls[0]["code"] == 'result = "${payload.outputs.a.result} $TOKEN"'
    assert calls[0]["inputs"] == {"v": "x", "t": "$TOKEN"}


async def test_script_file_is_read_from_the_vault(tmp_path, monkeypatch):
    approval_grants.set_workflow_auto(lambda wid: True)
    from platform_core import vault

    (tmp_path / "a.py").write_text("result = 2")
    monkeypatch.setattr(vault, "resolve_path", lambda rel: tmp_path / rel)
    calls: list = []
    await _run("    file: a.py\n", calls)
    assert calls[0]["code"] == "result = 2"
    with pytest.raises(StageError, match="not found"):
        await _run("    file: b.py\n", calls)
