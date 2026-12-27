# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tests for the manage_heartbeat tool guard rails.

Uses a real ``HeartbeatManager``/registry/store in a temp directory — a mock
manager is what hid the original ``manager.invoke`` bug in the first place.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from platform_core.connections.openapi_adapter import set_approver
from platform_core.tools.heartbeat_tool import (
    APPROVAL_PROMPT_MAX_CHARS,
    handle_heartbeat_manage_tool,
)

DRIVER_CODE = "\n".join([
    "from loom.heartbeat import HeartbeatDriver, HeartbeatEvent",
    "",
    "",
    "class Driver(HeartbeatDriver):",
    "    async def check(self, state):",
    "        return [], state",
    "",
])

HEARTBEAT_MD = (
    "---\n"
    "name: {name}\n"
    "description: {description}\n"
    "schedule: '@daily'\n"
    "enabled: true\n"
    "---\n"
    "Do the bundled thing.\n"
)


def _mk_heartbeat_dir(parent, name: str, description: str = "bundled driver"):
    d = parent / name
    d.mkdir()
    (d / "driver.py").write_text(DRIVER_CODE, encoding="utf-8")
    (d / "HEARTBEAT.md").write_text(
        HEARTBEAT_MD.format(name=name, description=description), encoding="utf-8",
    )
    return d


@pytest.fixture
def hb_env(tmp_path, monkeypatch):
    from loom.heartbeat import HeartbeatManager, HeartbeatRegistry, HeartbeatStore

    import platform_core.tools.heartbeat_tool as ht

    user_dir = tmp_path / "heartbeats"
    user_dir.mkdir()
    bundled_dir = tmp_path / "bundled"
    bundled_dir.mkdir()
    _mk_heartbeat_dir(bundled_dir, "calendar_trigger")

    registry = HeartbeatRegistry(heartbeats_dir=user_dir, additional_dirs=[bundled_dir])
    registry.scan()
    store = HeartbeatStore(tmp_path / "heartbeat.db")
    manager = HeartbeatManager(registry=registry, store=store)
    # Point the tool's bundled-dir check at the fixture's bundled dir.
    monkeypatch.setattr(ht, "DRIVERS_DIR", bundled_dir)
    return SimpleNamespace(
        manager=manager, user_dir=user_dir, bundled_dir=bundled_dir,
        registry=registry, store=store,
    )


@pytest.fixture(autouse=True)
def _approval_channel_reset():
    set_approver(None)
    yield
    set_approver(None)


def _approver(answer: str | None = "Yes", *, timed_out: bool = False, calls: list | None = None):
    class _Handler:
        async def invoke(self, args):
            if calls is not None:
                calls.append(args)
            return SimpleNamespace(
                ok=True, answer=answer, kind="choice",
                timed_out=timed_out, error=None,
            )

    set_approver(_Handler())


CREATE_ARGS = {
    "action": "create",
    "name": "weather_check",
    "description": "Check the weather every morning",
    "schedule": "@daily",
    "instructions": "Look outside and report.",
    "driver_code": DRIVER_CODE,
}


async def _handle(env, **overrides):
    args = {**CREATE_ARGS, **overrides}
    return json.loads(await handle_heartbeat_manage_tool(args, lambda: env.manager))


async def test_unavailable_without_manager():
    out = json.loads(await handle_heartbeat_manage_tool(dict(CREATE_ARGS), None))
    assert out["ok"] is False and "not initialised" in out["error"]


async def test_unknown_action(hb_env):
    out = await _handle(hb_env, action="restart", name="x")
    assert out["ok"] is False and "unknown action" in out["error"]


async def test_list_works_without_name(hb_env):
    out = json.loads(await handle_heartbeat_manage_tool(
        {"action": "list"}, lambda: hb_env.manager,
    ))
    assert out["ok"] is True
    assert "calendar_trigger" in out["message"]


async def test_create_needs_approval_channel_and_writes_nothing(hb_env):
    out = await _handle(hb_env)
    assert out["ok"] is False and "approval" in out["error"]
    assert not (hb_env.user_dir / "weather_check").exists()


async def test_create_approved_writes_files(hb_env):
    _approver("Yes")
    out = await _handle(hb_env)
    assert out["ok"] is True, out
    hb_dir = hb_env.user_dir / "weather_check"
    assert (hb_dir / "driver.py").read_text(encoding="utf-8") == DRIVER_CODE
    md = (hb_dir / "HEARTBEAT.md").read_text(encoding="utf-8")
    assert "name: weather_check" in md and "@daily" in md


async def test_create_declined_writes_nothing(hb_env):
    _approver("No")
    out = await _handle(hb_env)
    assert out["ok"] is False and "declined" in out["error"]
    assert not (hb_env.user_dir / "weather_check").exists()


async def test_create_timeout_writes_nothing(hb_env):
    _approver("ignored", timed_out=True)
    out = await _handle(hb_env)
    assert out["ok"] is False and "no answer in time" in out["error"]
    assert not (hb_env.user_dir / "weather_check").exists()


async def test_create_validates_before_asking(hb_env):
    calls: list = []
    _approver("Yes", calls=calls)
    for field in ("name", "description", "schedule", "driver_code"):
        args = {k: v for k, v in CREATE_ARGS.items() if k != field}
        out = json.loads(await handle_heartbeat_manage_tool(args, lambda: hb_env.manager))
        assert out["ok"] is False and field in out["error"], field
    out = json.loads(await handle_heartbeat_manage_tool(
        {**CREATE_ARGS, "schedule": "banana nonsense"}, lambda: hb_env.manager,
    ))
    assert out["ok"] is False and "schedule" in out["error"]
    assert calls == [], "approval must not be requested when validation fails"


async def test_create_rejects_oversized_driver_code(hb_env):
    calls: list = []
    _approver("Yes", calls=calls)
    out = await _handle(hb_env, **{
        **CREATE_ARGS,
        "driver_code": "x = 1\n" * (APPROVAL_PROMPT_MAX_CHARS // 4),
    })
    assert out["ok"] is False and "too large" in out["error"]
    assert not (hb_env.user_dir / "weather_check").exists()


async def test_invalid_names_refused_and_dir_intact(hb_env):
    before = sorted(p.name for p in hb_env.user_dir.iterdir())
    for bad in ("../escape", ".", "..", "/tmp/absolute", "has space"):
        out = json.loads(await handle_heartbeat_manage_tool(
            {"action": "delete", "name": bad}, lambda: hb_env.manager,
        ))
        assert out["ok"] is False, bad
    assert sorted(p.name for p in hb_env.user_dir.iterdir()) == before
    assert hb_env.user_dir.parent.name == hb_env.user_dir.parent.name  # home intact


async def test_bundled_heartbeat_protected(hb_env):
    for action in ("delete", "enable", "disable"):
        out = json.loads(await handle_heartbeat_manage_tool(
            {"action": action, "name": "calendar_trigger"}, lambda: hb_env.manager,
        ))
        assert out["ok"] is False and "bundled" in out["error"], action
    out = await _handle(hb_env, **{**CREATE_ARGS, "name": "calendar_trigger"})
    assert out["ok"] is False and "bundled" in out["error"]


async def test_full_lifecycle(hb_env):
    _approver("Yes")
    assert (await _handle(hb_env))["ok"] is True
    listing = json.loads(await handle_heartbeat_manage_tool(
        {"action": "list"}, lambda: hb_env.manager,
    ))
    assert "weather_check" in listing["message"]
    out = json.loads(await handle_heartbeat_manage_tool(
        {"action": "disable", "name": "weather_check"}, lambda: hb_env.manager,
    ))
    assert out["ok"] is True
    record = hb_env.registry.get("weather_check")
    assert record is not None and record.enabled is False
    out = json.loads(await handle_heartbeat_manage_tool(
        {"action": "enable", "name": "weather_check"}, lambda: hb_env.manager,
    ))
    assert out["ok"] is True and hb_env.registry.get("weather_check").enabled is True
    out = json.loads(await handle_heartbeat_manage_tool(
        {"action": "delete", "name": "weather_check"}, lambda: hb_env.manager,
    ))
    assert out["ok"] is True
    assert not (hb_env.user_dir / "weather_check").exists()
    assert hb_env.registry.get("weather_check") is None
