# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.
"""Runner of the workflow ``python`` stage: the gateway's server sandbox does the work."""

from __future__ import annotations

from typing import Any

import httpx

from platform_core.workflows.executor import StageError
from platform_core.workflows.python_stage import Runner

_DEFAULT_WAIT_S = 3600  # the gateway enforces the real limit (the group's)


def make_python_runner(
    gateway_url: str, instance_token: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> Runner:
    async def run(request: dict[str, Any]) -> dict[str, Any]:
        wait = (request.get("timeout_seconds") or _DEFAULT_WAIT_S) + 60
        try:
            async with httpx.AsyncClient(timeout=wait, transport=transport) as client:
                resp = await client.post(
                    f"{gateway_url}/internal/workflows/python",
                    headers={"Authorization": f"Bearer {instance_token}"},
                    json=request,
                )
        except httpx.HTTPError as exc:
            raise StageError(f"gateway unreachable: {type(exc).__name__}") from exc
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code == 200 and data.get("ok") is True:
            return {"result": data.get("result"), "stdout": data.get("stdout") or ""}
        err = data.get("error") or {}
        code = str(err.get("code") or f"http_{resp.status_code}")
        raise StageError(
            f"{code}: {str(err.get('message') or 'the script did not run')[:1600]}",
            {"error_code": code},
            retryable=code != "python_not_enabled",
        )

    return run
