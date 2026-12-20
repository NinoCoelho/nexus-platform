"""Master-chat gating and dispatch approval tiers of coordinator tools."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from platform_core import coordinator, coordinator_tools as ct

MASTER = "master-sid"


class FakeStore:
    def __init__(self, sessions):
        self._s = sessions

    def get(self, sid):
        return self._s.get(sid)

    def list(self, *a, **k):
        return []


class Svc(coordinator.CoordinatorService):
    """Real service logic with an injectable config (no disk/config load)."""

    def __init__(self, store, auto_approve=()):
        super().__init__(store, agent=None, tracker=None)
        self._cfg = SimpleNamespace(session_id=MASTER, auto_approve=list(auto_approve))

    @property
    def config(self):
        return self._cfg


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("NEXUS_PLATFORM_MASTER", raising=False)
    prev = coordinator.get_service()
    yield
    coordinator.set_service(prev)


def _install(auto_approve=(), sessions=None):
    sessions = sessions if sessions is not None else {
        "s1": SimpleNamespace(project_id="projA", history=[]),
    }
    svc = Svc(FakeStore(sessions), auto_approve)
    coordinator.set_service(svc)
    return svc


async def _dispatch(sid=MASTER, **extra):
    args = {"session_id": "s1", "message": "hi", **extra}
    return json.loads(await ct.handle_session_dispatch(args, sid))


async def test_tools_report_unavailable_without_service():
    coordinator.set_service(None)
    for call in (
        ct.handle_nexus_sessions({"action": "projects"}, MASTER),
        ct.handle_session_dispatch({"session_id": "s1", "message": "x"}, MASTER),
        ct.handle_bot_config({"action": "list"}, MASTER),
        ct.handle_teams({"action": "list"}, MASTER),
    ):
        out = json.loads(await call)
        assert out["ok"] is False and "not wired" in out["error"]


@pytest.mark.parametrize("sid", ["other-session", None, ""])
async def test_non_master_session_is_refused_everywhere(sid):
    _install()
    outs = [
        await ct.handle_nexus_sessions({"action": "projects"}, sid),
        await ct.handle_session_dispatch({"session_id": "s1", "message": "x"}, sid),
        await ct.handle_bot_config({"action": "list"}, sid),
        await ct.handle_teams({"action": "list"}, sid),
    ]
    for raw in outs:
        out = json.loads(raw)
        assert out["ok"] is False
        assert "coordinator" in out["error"]


async def test_platform_master_env_enables_gate(monkeypatch):
    _install()
    monkeypatch.setenv("NEXUS_PLATFORM_MASTER", "1")
    out = json.loads(await ct.handle_session_dispatch({"session_id": "s1", "message": "x"}, "someone"))
    # Past the gate: the unapproved dispatch now asks for confirmation.
    assert out.get("needs_confirmation") is True


async def test_platform_master_env_other_value_does_not_enable(monkeypatch):
    _install()
    monkeypatch.setenv("NEXUS_PLATFORM_MASTER", "true")
    out = json.loads(await ct.handle_session_dispatch({"session_id": "s1", "message": "x"}, "someone"))
    assert "needs_confirmation" not in out and out["ok"] is False


async def test_dispatch_needs_confirmation_by_default():
    _install()
    out = await _dispatch()
    assert out["ok"] is False and out["needs_confirmation"] is True
    assert out["session_id"] == "s1"


async def test_dispatch_refuses_coordinator_target_and_blank_and_unknown():
    _install(auto_approve=["all"])
    assert "itself" in (await _dispatch(session_id=MASTER))["error"]
    assert "message is required" in (await _dispatch(message="   "))["error"]
    assert "unknown session" in (await _dispatch(session_id="nope"))["error"]


@pytest.mark.parametrize(
    "rules,approved",
    [
        ([], False),
        (["all"], True),
        (["ALL"], True),
        (["*"], True),
        (["projA"], True),
        (["PROJA"], True),
        (["projB"], False),
    ],
)
def test_dispatch_approved_tiers(rules, approved):
    svc = _install(auto_approve=rules)
    assert svc._dispatch_approved("projA") is approved


def test_project_rule_does_not_approve_unprojected_session():
    svc = _install(auto_approve=["projA"])
    assert svc._dispatch_approved(None) is False


async def test_confirmed_dispatch_launches_turn(monkeypatch):
    calls = []

    async def fake_launch(**kw):
        calls.append(kw)
        return SimpleNamespace(error=None, queued=False, runner=None)

    from platform_core.server.services import turn_launcher

    monkeypatch.setattr(turn_launcher, "launch_turn", fake_launch)
    _install()
    out = await _dispatch(confirmed=True, wait=False)
    assert out == {"ok": True, "dispatched": True, "session_id": "s1"}
    assert calls and calls[0]["message"] == "hi" and calls[0]["origin"] == "coordinator"


async def test_unconfirmed_dispatch_never_launches(monkeypatch):
    from platform_core.server.services import turn_launcher

    async def boom(**kw):  # pragma: no cover - must not run
        raise AssertionError("launch_turn must not be called")

    monkeypatch.setattr(turn_launcher, "launch_turn", boom)
    _install()
    assert (await _dispatch())["needs_confirmation"] is True


async def test_launch_error_is_returned(monkeypatch):
    from platform_core.server.services import turn_launcher

    async def fake_launch(**kw):
        return SimpleNamespace(error="busy", queued=False, runner=None)

    monkeypatch.setattr(turn_launcher, "launch_turn", fake_launch)
    _install(auto_approve=["all"])
    assert await _dispatch() == {"ok": False, "error": "busy"}
