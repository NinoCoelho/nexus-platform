# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``python`` workflow stages, run in the user's server sandbox.

Auth = the worker's instance token. Whether the run was approved is decided by
the worker (workflow "automatic execution" or scheduled YOLO), like the
``confirmed`` flag of the server terminal. Never runs on a satellite.

Script and inputs travel on stdin: no size limit of argv, and nothing of theirs
in the host's process list or in the audit (which keeps a hash of the script).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import shlex
import textwrap
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .capabilities import flag_allowed
from .llm_proxy import _instance_handle
from .sandbox_secrets import referenced_secrets
from .terminal_dispatch import _check_quota, _err, _execute
from .terminal_sandbox import terminal_policy

router = APIRouter()

MAX_CODE_BYTES = 64_000
MAX_BODY_BYTES = 5_000_000

_BOOTSTRAP = textwrap.dedent("""\
    import io, json, sys
    req = json.load(sys.stdin)
    sys.stdin = io.StringIO()
    scope = {"__name__": "__main__", "inputs": req["inputs"]}
    try:
        exec(compile(req["code"], "<stage>", "exec"), scope)
    except SystemExit as e:
        if e.code not in (None, 0):
            raise
    out = json.dumps(scope.get("result"), allow_nan=False)
    sys.stdout.write(chr(10) + req["marker"] + out)
""")


@router.post("/internal/workflows/python")
async def run_python(request: Request) -> JSONResponse:
    handle, auth_error = _instance_handle(request)
    if auth_error is not None:
        return auth_error
    platform = request.app.state.platform
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return _err(413, "input_too_large", "script input is too large")
    try:
        body: Any = json.loads(raw)
        code = body["code"]
        inputs = body.get("inputs") or {}
        timeout = body.get("timeout_seconds")
    except (ValueError, KeyError, TypeError, AttributeError):
        code, inputs, timeout = None, None, None
    if not (isinstance(code, str) and isinstance(inputs, dict)
            and (timeout is None or (isinstance(timeout, int) and timeout > 0))):
        return _err(400, "invalid_request", "expected {code, inputs, timeout_seconds}")
    if len(code.encode()) > MAX_CODE_BYTES:
        return _err(413, "code_too_large", "script is too large")

    user = platform.store.get_user(handle.user_id)
    plan = platform.store.get_plan(user["plan_id"])
    policy = terminal_policy(plan)
    if policy is None or not flag_allowed(plan, "can_workflows"):
        return _err(403, "python_not_enabled",
                    "python stages need workflows and the server terminal enabled for your group")
    sandbox = getattr(platform, "terminal_sandbox", None)
    if sandbox is None or not await sandbox.available():
        return _err(503, "server_terminal_unavailable", "the server sandbox is unavailable right now")
    workspace = Path(str(user["home_path"])) / "terminal-workspace"
    quota = await _check_quota(workspace, policy)
    if isinstance(quota, JSONResponse):
        return quota

    marker = f"nexus-result-{secrets.token_hex(16)}:"
    label = f"{str(body.get('workflow_id'))[:80]}/{str(body.get('stage_id'))[:80]}"
    resp = await _execute(
        sandbox=sandbox, store=platform.store, user=user, policy=policy,
        command=f"python -I -c {shlex.quote(_BOOTSTRAP)}",
        cwd=None, timeout_s=timeout or policy.timeout_s, workspace=workspace,
        is_disconnected=request.is_disconnected, auto_confirmed=False,
        secrets=referenced_secrets(platform.config, platform.store, str(user["id"]), code),
        stdin=json.dumps({"code": code, "inputs": inputs, "marker": marker}).encode(),
        audit_command=f"workflow python {label} sha256:{hashlib.sha256(code.encode()).hexdigest()}",
    )
    if resp.status_code != 200:
        return resp
    return _outcome(json.loads(resp.body)["result"], marker)


def _outcome(run: dict[str, Any], marker: str) -> JSONResponse:
    stderr = str(run.get("stderr") or "")
    if run.get("timed_out"):
        return _err(422, "python_timeout", "the script ran out of time")
    if run.get("exit_code") != 0:
        # the end of a traceback is the useful part
        return _err(422, "python_failed",
                    f"exit code {run.get('exit_code')}: {stderr[-1500:] or run.get('error') or ''}")
    if run.get("stdout_ref"):
        return _err(422, "python_output_too_large",
                    "result plus printed text is over the limit: write large data to a file "
                    "in /workspace and return its path")
    stdout, found, result = str(run.get("stdout") or "").rpartition("\n" + marker)
    if not found:
        return _err(422, "python_failed", "the script ended without returning")
    return JSONResponse({"ok": True, "result": json.loads(result), "stdout": stdout})
