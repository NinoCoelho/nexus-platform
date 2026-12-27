# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tests for ``PlatformHeartbeatScheduler`` (the user-heartbeat turn runner).

Runs the real scheduler class and the real ``run_background_turn`` pipeline on
top of a fake agent/session store, plus real loom stores in a temp directory.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from loom.heartbeat import HeartbeatRegistry, HeartbeatStore
from loom.heartbeat.types import HeartbeatEvent, HeartbeatRecord

from platform_core.heartbeat_log import HeartbeatLogStore
from platform_core.server.heartbeat_runner import (
    MAX_PENDING_TURNS_PER_HEARTBEAT,
    PlatformHeartbeatScheduler,
)

INSTRUCTIONS = "Check the weather and write a note."


class _FakeSessions:
    """Platform-SessionStore-shaped fake: create/mark_hidden + run_background_turn needs."""

    def __init__(self):
        self.created: list[dict] = []

    def create(self, *, context, origin, project_id=None):
        sid = f"hb-{len(self.created) + 1}"
        self.created.append(
            {"id": sid, "context": context, "origin": origin, "hidden": False},
        )
        return SimpleNamespace(id=sid)

    def mark_hidden(self, sid, hidden=True):
        for s in self.created:
            if s["id"] == sid:
                s["hidden"] = bool(hidden)

    def get_or_create(self, sid):
        return SimpleNamespace(id=sid, history=[], context=None)

    def replace_history(self, *a, **k): ...
    def bump_usage(self, *a, **k): ...
    def persist_partial_turn(self, *a, **k): ...


class _FakeAgent:
    """run_turn_stream-shaped fake that records seeds and concurrency."""

    def __init__(self, *, delay: float = 0.0, fail: bool = False):
        self.delay = delay
        self.fail = fail
        self.seeds: list[str] = []
        self.max_concurrent = 0
        self._running = 0

    async def run_turn_stream(self, seed_message, **kw):
        self.seeds.append(seed_message)
        self._running += 1
        self.max_concurrent = max(self.max_concurrent, self._running)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if self.fail:
                raise RuntimeError("boom")
            yield {"type": "done", "messages": ["ok"], "usage": {}, "iterations": 1}
        finally:
            self._running -= 1


def _record(source_dir, heartbeat_id="weather_check") -> HeartbeatRecord:
    return HeartbeatRecord(
        id=heartbeat_id,
        name=heartbeat_id,
        description="check",
        schedule="@daily",
        enabled=True,
        instructions=INSTRUCTIONS,
        source_dir=source_dir,
        driver=SimpleNamespace(),
    )


def _event(name="tick", payload=None) -> HeartbeatEvent:
    return HeartbeatEvent(name=name, payload=payload or {"k": 1})


@pytest.fixture
def env(tmp_path):
    user_dir = tmp_path / "heartbeats"
    user_dir.mkdir()
    registry = HeartbeatRegistry(heartbeats_dir=user_dir, additional_dirs=[])
    registry.scan()
    return SimpleNamespace(
        tmp_path=tmp_path,
        user_dir=user_dir,
        registry=registry,
        store=HeartbeatStore(tmp_path / "heartbeat.db"),
        log_store=HeartbeatLogStore(tmp_path / "firelog.db"),
        sessions=_FakeSessions(),
    )


def _make_scheduler(env, agent, *, driver_timeout=300.0) -> PlatformHeartbeatScheduler:
    return PlatformHeartbeatScheduler(
        env.registry,
        env.store,
        sessions=env.sessions,
        agent=agent,
        log_store=env.log_store,
        driver_timeout=driver_timeout,
    )


async def _drain(sched: PlatformHeartbeatScheduler, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while sched._turn_tasks and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert not sched._turn_tasks, "heartbeat turns did not finish"


def _log_entries(env, heartbeat_id) -> list:
    return env.log_store.list_log(heartbeat_id=heartbeat_id, limit=100)


async def test_event_runs_turn_with_instructions_and_logs_done(env):
    agent = _FakeAgent()
    sched = _make_scheduler(env, agent)
    rec = _record(env.user_dir)
    stub = await sched._invoke_agent(rec, _event(payload={"temp": 21}))
    assert stub.reply == ""  # returns immediately; the turn is detached
    await _drain(sched)

    assert len(agent.seeds) == 1
    seed = agent.seeds[0]
    assert INSTRUCTIONS in seed and "tick" in seed and "temp" in seed
    session = env.sessions.created[0]
    assert session["origin"]["kind"] == "heartbeat"
    assert session["origin"]["source"] == rec.id
    assert session["hidden"] is True

    entries = _log_entries(env, rec.id)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.status == "done"
    assert entry.event_type == "heartbeat"
    assert entry.session_id == session["id"]
    assert entry.duration_ms is not None


async def test_failed_turn_is_logged_failed_and_scheduler_continues(env):
    agent = _FakeAgent(fail=True)
    sched = _make_scheduler(env, agent)
    rec = _record(env.user_dir)
    await sched._invoke_agent(rec, _event(name="first"))
    await _drain(sched)
    assert _log_entries(env, rec.id)[0].status == "failed"

    # A later event still runs — the failure never took the scheduler down.
    agent.fail = False
    await sched._invoke_agent(rec, _event(name="second"))
    await _drain(sched)
    statuses = [e.status for e in _log_entries(env, rec.id)]
    assert statuses.count("done") == 1 and statuses.count("failed") == 1


async def test_turn_outlives_driver_timeout(env):
    # In-place this would be cut off by the scheduler's wait_for(driver_timeout).
    agent = _FakeAgent(delay=0.4)
    sched = _make_scheduler(env, agent, driver_timeout=0.1)
    rec = _record(env.user_dir)
    await sched._invoke_agent(rec, _event())
    await _drain(sched, timeout=10.0)
    assert len(agent.seeds) == 1
    assert _log_entries(env, rec.id)[0].status == "done"


async def test_same_heartbeat_events_run_in_sequence(env):
    agent = _FakeAgent(delay=0.15)
    sched = _make_scheduler(env, agent)
    rec = _record(env.user_dir)
    await sched._invoke_agent(rec, _event(name="e1"))
    await sched._invoke_agent(rec, _event(name="e2"))
    await _drain(sched)
    assert len(agent.seeds) == 2
    assert agent.max_concurrent == 1, "events of one heartbeat must never overlap"


async def test_bundled_heartbeat_never_gets_a_turn(env, monkeypatch):
    import platform_core.server.heartbeat_runner as hr

    bundled = env.tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "calendar_trigger").mkdir()
    monkeypatch.setattr(hr, "DRIVERS_DIR", bundled)

    agent = _FakeAgent()
    sched = _make_scheduler(env, agent)
    rec = _record(bundled / "calendar_trigger", heartbeat_id="calendar_trigger")
    await sched._invoke_agent(rec, _event(name="should-not-run"))
    await asyncio.sleep(0.1)
    assert agent.seeds == []
    assert env.sessions.created == []
    assert sched._turn_tasks == set()
    assert _log_entries(env, "calendar_trigger") == []


async def test_pending_cap_drops_events_when_turns_back_up(env):
    agent = _FakeAgent(delay=0.25)
    sched = _make_scheduler(env, agent)
    rec = _record(env.user_dir, heartbeat_id="backed_up")
    for i in range(MAX_PENDING_TURNS_PER_HEARTBEAT + 2):
        await sched._invoke_agent(rec, _event(name=f"e{i}"))
    await _drain(sched, timeout=10.0)
    assert len(agent.seeds) == MAX_PENDING_TURNS_PER_HEARTBEAT
    statuses = [e.status for e in _log_entries(env, "backed_up")]
    assert statuses.count("skipped") == 2
    assert statuses.count("done") == MAX_PENDING_TURNS_PER_HEARTBEAT


async def test_stop_cancels_pending_turns(env):
    agent = _FakeAgent(delay=2.0)
    sched = _make_scheduler(env, agent)
    rec = _record(env.user_dir, heartbeat_id="slowpoke")
    await sched._invoke_agent(rec, _event())
    await asyncio.sleep(0.15)  # let the task start and take the lock
    assert sched._turn_tasks
    sched.stop()
    await asyncio.sleep(0.1)
    assert all(t.cancelled() or t.done() for t in sched._turn_tasks)
    entries = _log_entries(env, "slowpoke")
    assert entries and entries[0].status == "failed"


async def test_loom_sessions_stays_none(env):
    # The platform SessionStore must never be handed to loom's own session path.
    sched = _make_scheduler(env, _FakeAgent())
    assert sched.sessions is None
