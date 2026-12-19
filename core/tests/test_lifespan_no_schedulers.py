# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""NEXUS_PLATFORM_NO_SCHEDULERS (set by the gateway for offboarded accounts' read-only
handover workers): the lifespan must not start workflow triggers, dashboard republish or
the heartbeat/calendar scheduler. Unset, it starts all three."""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from platform_core.server import app_lifespan as al
from platform_core.server import dashboard_wiring, workflow_wiring

_PREFIXES = ("_startup_", "_shutdown_", "_start_", "_setup_", "_notice_")


async def _run_lifespan(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def stub(name: str, *, is_async: bool, ret=None):
        if is_async:
            async def f(*_a, **_k):
                calls.append(name)
                return ret
        else:
            def f(*_a, **_k):
                calls.append(name)
                return ret
        return f

    # Neutralise every other startup/shutdown step: only the scheduler ones are observed.
    for name, fn in list(vars(al).items()):
        if name.startswith(_PREFIXES) and inspect.isfunction(fn):
            ret = None
            if name == "_start_vault_cache_listener":
                ret = SimpleNamespace()
            monkeypatch.setattr(al, name, stub(name, is_async=inspect.iscoroutinefunction(fn), ret=ret))
    monkeypatch.setattr(al, "_startup_heartbeat_calendar", stub("heartbeat", is_async=False))
    monkeypatch.setattr(workflow_wiring, "start_workflows", stub("workflows", is_async=False))
    monkeypatch.setattr(workflow_wiring, "stop_workflows", stub("stop_workflows", is_async=True))
    monkeypatch.setattr(dashboard_wiring, "start_dashboards", stub("dashboards", is_async=True))
    monkeypatch.setattr(dashboard_wiring, "stop_dashboards", stub("stop_dashboards", is_async=True))

    async def aclose() -> None:
        calls.append("agent_aclose")

    state = {
        "graphrag_cfg": None, "nexus_cfg": object(), "mutable_state": {},
        "agent": SimpleNamespace(aclose=aclose), "sessions": object(),
        "job_tracker": object(), "publish_job_event": lambda *a, **k: None,
    }
    async with al.create_lifespan(state)(FastAPI()):
        pass
    return calls


def test_no_schedulers_flag_skips_workflows_dashboards_and_heartbeat(monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_PLATFORM_NO_SCHEDULERS", "1")
    calls = asyncio.run(_run_lifespan(monkeypatch))
    assert "agent_aclose" in calls  # the lifespan really ran end to end
    assert not {"workflows", "dashboards", "heartbeat"} & set(calls)


def test_schedulers_start_when_flag_is_unset(monkeypatch) -> None:
    monkeypatch.delenv("NEXUS_PLATFORM_NO_SCHEDULERS", raising=False)
    calls = asyncio.run(_run_lifespan(monkeypatch))
    assert {"workflows", "dashboards", "heartbeat"} <= set(calls)
    assert calls.index("workflows") < calls.index("dashboards") < calls.index("heartbeat")
