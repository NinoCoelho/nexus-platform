# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Characterization of ``create_app`` / ``create_lifespan`` (behavior-preserving refactor guard).

* every registered route (method+path, in registration order) and the middleware
  class order are pinned by ``fixtures/app_routes_snapshot.json``;
* the lifespan startup/shutdown step order is pinned;
* the LoopbackOrTokenMiddleware tripwire (proxy headers -> 401) is pinned.

Regenerate the snapshot only on an intentional change:
``NEXUS_UPDATE_APP_SNAPSHOT=1 pytest core/tests/test_app_characterization.py``.
"""

from __future__ import annotations

import inspect
import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

import platform_core.home as home
from platform_core.agent.llm import ChatMessage, ChatResponse, LLMProvider, StopReason, ToolSpec
from platform_core.agent.loop import Agent
from platform_core.server import app_lifespan as al
from platform_core.server import dashboard_wiring, workflow_wiring
from platform_core.server.app import create_app
from platform_core.server.session_store import SessionStore
from platform_core.server.settings import SettingsStore
from platform_core.skills.registry import SkillRegistry

_FIXTURE = Path(__file__).parent / "fixtures" / "app_routes_snapshot.json"


class _P(LLMProvider):
    async def chat(self, messages: list[ChatMessage], *, tools: list[ToolSpec] | None = None,
                   model: str | None = None, max_tokens: int | None = None) -> ChatResponse:
        return ChatResponse(content="ok", stop_reason=StopReason.STOP)


@pytest.fixture()
def built_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    home.set_user_home(tmp_path)
    monkeypatch.setenv("NEXUS_SKIP_LOCAL_LLM_RESTART", "1")
    monkeypatch.setenv("NEXUS_DISABLE_VAULT_WATCH", "1")
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", "")
    ui = tmp_path / "ui-dist"
    ui.mkdir()
    (ui / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setenv("NEXUS_UI_DIST", str(ui))  # deterministic SPA catch-all
    registry = SkillRegistry(tmp_path / "skills")
    agent = Agent(provider=_P(), registry=registry)
    app = create_app(
        agent=agent, registry=registry,
        sessions=SessionStore(db_path=tmp_path / "sessions.sqlite"),
        settings_store=SettingsStore(path=tmp_path / "settings.json"),
    )
    yield app
    home.set_user_home(None)


def _flatten(routes, prefix: str = "") -> list[list[str]]:
    out: list[list[str]] = []
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None:  # FastAPI >= 0.16x lazy include_router wrapper
            ctx = getattr(r, "include_context", None)
            out.extend(_flatten(inner.routes, prefix + (getattr(ctx, "prefix", "") or "")))
            continue
        methods = sorted(getattr(r, "methods", None) or [])
        out.append([",".join(methods) or "-", prefix + (getattr(r, "path", "") or ""),
                    type(r).__name__])
    return out


def _describe(app: FastAPI) -> dict:
    return {"routes": _flatten(app.routes), "middleware": [m.cls.__name__ for m in app.user_middleware]}


def test_route_and_middleware_snapshot(built_app: FastAPI) -> None:
    got = _describe(built_app)
    if os.environ.get("NEXUS_UPDATE_APP_SNAPSHOT"):
        _FIXTURE.parent.mkdir(exist_ok=True)
        _FIXTURE.write_text(json.dumps(got, indent=1) + "\n", encoding="utf-8")
    want = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    assert got["middleware"] == want["middleware"]
    assert got["routes"] == want["routes"]


def test_app_state_wiring(built_app: FastAPI) -> None:
    for attr in ("agent", "sessions", "settings_store", "registry", "mutable_state",
                 "graphrag_cfg", "ask_user_handler", "terminal_procs", "job_tracker"):
        assert hasattr(built_app.state, attr), attr
    agent = built_app.state.agent
    for attr in ("_ask_user_handler", "_page_handler", "_site_credentials_handler",
                 "_terminal_handler", "_notify_user_handler", "_sessions", "_trace",
                 "_dispatcher"):
        assert getattr(agent, attr) is not None, attr
    h = agent._handlers
    assert h.subagent_runner and h.bot_consult_runner and h.delegate_on_complete
    assert h.delegate_job_tracker is built_app.state.job_tracker


async def _status(app: FastAPI, path: str, *, client_host: str, headers: dict | None = None) -> int:
    transport = httpx.ASGITransport(app=app, client=(client_host, 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        return (await ac.get(path, headers=headers or {})).status_code


async def test_loopback_tripwire(built_app: FastAPI) -> None:
    for h in ({"x-forwarded-for": "1.2.3.4"}, {"x-forwarded-host": "x"}, {"cf-ray": "1"},
              {"cf-connecting-ip": "1.1.1.1"}, {"ngrok-trace-id": "1"}):
        assert await _status(built_app, "/health", client_host="127.0.0.1", headers=h) == 401, h
    # no proxy header + loopback -> passes the gate (no 401)
    assert await _status(built_app, "/health", client_host="127.0.0.1") != 401
    # non-loopback without token -> 401 on a normal path, /health stays free
    assert await _status(built_app, "/sessions", client_host="100.64.0.5") == 401
    assert await _status(built_app, "/health", client_host="100.64.0.5") != 401


# ── lifespan ────────────────────────────────────────────────────────────────

_PREFIXES = ("_startup_", "_shutdown_", "_start_", "_setup_", "_notice_")

_EXPECTED_ORDER = [
    "_startup_local_migration", "_setup_nexus_logging", "_startup_event_bus",
    "_start_vault_cache_listener", "_startup_tmp_dir_sweep", "_startup_vault_watcher",
    "_startup_reconcile_cards", "_startup_local_llm", "_startup_ocr", "_startup_bot_messages", "_startup_hitl_sweep",
    "_startup_graphrag", "_notice_orphan_workflows", "start_workflows", "start_dashboards",
    "_startup_heartbeat_calendar", "_startup_mcp_manager", "_startup_mcp_server_mode",
    "_startup_context_window_discovery",
    "<yield>",
    "_shutdown_context_window_discovery", "_shutdown_vault_cache", "_shutdown_vault_watcher",
    "_shutdown_heartbeat", "stop_workflows", "stop_dashboards", "_shutdown_bot_messages", "_shutdown_local_llm",
    "_shutdown_ocr", "_shutdown_memory_store", "_shutdown_dream_store", "_shutdown_mcp",
    "_shutdown_browser", "agent_aclose",
]


def _stub_lifespan(monkeypatch: pytest.MonkeyPatch, calls: list[str], *, fail: str | None = None) -> dict:
    def stub(name: str, *, is_async: bool, ret=None):
        def record():
            calls.append(name)
            if name == fail:
                raise RuntimeError("boom " + name)
            return ret
        if is_async:
            async def f(*_a, **_k):
                return record()
        else:
            def f(*_a, **_k):
                return record()
        return f

    for name, fn in list(vars(al).items()):
        if name.startswith(_PREFIXES) and inspect.isfunction(fn):
            ret = SimpleNamespace() if name == "_start_vault_cache_listener" else None
            monkeypatch.setattr(al, name, stub(name, is_async=inspect.iscoroutinefunction(fn), ret=ret))
    monkeypatch.setattr(workflow_wiring, "start_workflows", stub("start_workflows", is_async=False))
    monkeypatch.setattr(workflow_wiring, "stop_workflows", stub("stop_workflows", is_async=True))
    monkeypatch.setattr(dashboard_wiring, "start_dashboards", stub("start_dashboards", is_async=True))
    monkeypatch.setattr(dashboard_wiring, "stop_dashboards", stub("stop_dashboards", is_async=True))

    async def aclose() -> None:
        calls.append("agent_aclose")

    return {
        "graphrag_cfg": None, "nexus_cfg": object(), "mutable_state": {},
        "agent": SimpleNamespace(aclose=aclose), "sessions": object(),
        "job_tracker": object(), "publish_job_event": lambda *a, **k: None,
    }


async def test_lifespan_step_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEXUS_PLATFORM_NO_SCHEDULERS", raising=False)
    calls: list[str] = []
    state = _stub_lifespan(monkeypatch, calls)
    async with al.create_lifespan(state)(FastAPI()):
        calls.append("<yield>")
    assert calls == _EXPECTED_ORDER


async def test_lifespan_shutdown_runs_on_body_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEXUS_PLATFORM_NO_SCHEDULERS", raising=False)
    calls: list[str] = []
    state = _stub_lifespan(monkeypatch, calls)
    with pytest.raises(ValueError):
        async with al.create_lifespan(state)(FastAPI()):
            raise ValueError("body")
    assert calls[-1] == "agent_aclose" and "_shutdown_browser" in calls


async def test_lifespan_startup_failure_is_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    """A raising startup step propagates (no yield, no shutdown) — as before."""
    monkeypatch.delenv("NEXUS_PLATFORM_NO_SCHEDULERS", raising=False)
    calls: list[str] = []
    state = _stub_lifespan(monkeypatch, calls, fail="_startup_local_llm")
    with pytest.raises(RuntimeError, match="boom"):
        async with al.create_lifespan(state)(FastAPI()):
            pass
    assert calls[-1] == "_startup_local_llm"


def test_real_lifespan_smoke_via_testclient(built_app: FastAPI) -> None:
    from fastapi.testclient import TestClient

    with TestClient(built_app) as c:
        assert c.get("/health").status_code == 200
