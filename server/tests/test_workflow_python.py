"""``/internal/workflows/python``: permissions, sandbox call, result parsing, audit."""

from __future__ import annotations

import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nexus_platform_server import routes_workflow_python as route
from nexus_platform_server.terminal_sandbox import ExecResult


class Sandbox:
    """Runs the real bootstrap locally, so the stdin protocol is exercised."""

    def __init__(self):
        self.calls = []

    async def available(self):
        return True

    def container_name(self, user_id):
        return f"c-{user_id}"

    async def exec(self, **kw):
        self.calls.append(kw)
        proc = subprocess.run(
            [sys.executable, "-I", "-c", route._BOOTSTRAP], input=kw["stdin"], capture_output=True
        )
        return ExecResult(
            ok=proc.returncode == 0, exit_code=proc.returncode,
            stdout=proc.stdout.decode(), stderr=proc.stderr.decode(),
        )


def _client(monkeypatch, tmp_path, flags):
    sandbox, audit = Sandbox(), []
    store = SimpleNamespace(
        get_user=lambda uid: {"id": uid, "plan_id": "p", "home_path": str(tmp_path), "status": "active"},
        get_plan=lambda pid: {"id": "p", "flags_json": json.dumps(flags)},
        insert_terminal_audit=lambda **kw: audit.append(kw),
    )
    app = FastAPI()
    app.include_router(route.router)
    app.state.platform = SimpleNamespace(store=store, terminal_sandbox=sandbox, config=None)
    monkeypatch.setattr(route, "_instance_handle", lambda request: (SimpleNamespace(user_id="u1"), None))
    monkeypatch.setattr(route, "referenced_secrets", lambda *a: {})
    return TestClient(app), sandbox, audit


ON = {"can_server_terminal": True, "can_workflows": True}


def _post(client, code, inputs=None):
    return client.post("/internal/workflows/python", json={
        "code": code, "inputs": inputs or {}, "workflow_id": "w", "stage_id": "s",
    })


def test_result_stdout_and_audit_without_the_script(monkeypatch, tmp_path):
    client, sandbox, audit = _client(monkeypatch, tmp_path, ON)
    resp = _post(client, "print('hi')\nresult = {'n': len(inputs['rows'])}", {"rows": [1, 2]})
    assert resp.json() == {"ok": True, "result": {"n": 2}, "stdout": "hi\n"}
    assert "print" not in sandbox.calls[0]["command"].split("json.load")[0]
    assert audit[0]["command"].startswith("workflow python w/s sha256:")


@pytest.mark.parametrize("code,error", [
    ("raise ValueError('boom')", "boom"),
    ("result = object()", "not JSON serializable"),
    ("import os\nos._exit(0)", "without returning"),
])
def test_script_failures(monkeypatch, tmp_path, code, error):
    client, _, _ = _client(monkeypatch, tmp_path, ON)
    resp = _post(client, code)
    assert resp.status_code == 422 and error in resp.json()["error"]["message"]


@pytest.mark.parametrize("flags", [{}, {"can_workflows": True}, {"can_server_terminal": True}])
def test_needs_both_flags(monkeypatch, tmp_path, flags):
    client, sandbox, _ = _client(monkeypatch, tmp_path, flags)
    assert _post(client, "result = 1").status_code == 403
    assert not sandbox.calls


def test_bad_body_and_quota(monkeypatch, tmp_path):
    client, sandbox, _ = _client(monkeypatch, tmp_path, {**ON, "terminal_disk_mb": 1})
    assert client.post("/internal/workflows/python", json=[]).status_code == 400
    (tmp_path / "terminal-workspace").mkdir()
    (tmp_path / "terminal-workspace" / "big").write_bytes(b"0" * 2_000_000)
    assert _post(client, "result = 1").status_code == 413
    assert not sandbox.calls
