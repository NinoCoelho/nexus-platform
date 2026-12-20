# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Characterization of ``precheck_context_window`` and ``launch_turn``.

Pins the rescue ladder (idle checkpoint -> compact -> hard_trim -> error) and
the launch pipeline (guards, queueing, routing, attachments, runner start) so
the internals can be split without changing behavior.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from platform_core.server.services import turn_launcher as tl


class Msg:
    def __init__(self, content: str):
        self.content = content
        self.tool_calls: list = []
        self.role = "user"


def _tokens(msgs) -> int:
    total = 0
    for m in msgs or []:
        c = m.content
        total += len(c) if isinstance(c, str) else 10 * len(c)
    return total


@pytest.fixture
def ladder(monkeypatch):
    """Deterministic window: 1000 budget, 1 char == 1 token."""
    from platform_core.agent.loop import compact, overflow, zones

    state: dict[str, Any] = {
        "idle_hours": 12.0,
        "calls": [],
        "compact": None,
        "trim": None,
        "too_many": False,
    }
    monkeypatch.setattr(tl, "_resolve_context_window", lambda m: ("m", 1000))
    monkeypatch.setattr(overflow, "usable_tokens", lambda w: w)
    monkeypatch.setattr(overflow, "estimate_tokens", _tokens)
    monkeypatch.setattr(overflow, "check_message_count", lambda h: state["too_many"])
    monkeypatch.setattr(zones, "classify_zone", lambda t, b: "yellow" if t > 0 else "green")
    monkeypatch.setattr(
        tl,
        "load_config",
        lambda: SimpleNamespace(agent=SimpleNamespace(idle_compact_hours=state["idle_hours"])),
    )

    async def fake_compact(history, **kw):
        state["calls"].append(("compact", kw))
        fn = state["compact"]
        if fn is None:
            return history, None
        return fn(history)

    def fake_trim(history, *, target_tokens, session_id=None):
        state["calls"].append(("trim", target_tokens))
        fn = state["trim"]
        if fn is None:
            return history, 0
        return fn(history, target_tokens)

    monkeypatch.setattr(compact, "compact_and_summarize", fake_compact)
    monkeypatch.setattr(compact, "hard_trim", fake_trim)
    return state


def _kinds(state):
    return [c[0] for c in state["calls"]]


async def test_precheck_fits_is_noop(ladder):
    hist = [Msg("a" * 100)]
    out, err = await tl.precheck_context_window(hist, "hi", "m")
    assert out is hist and err is None and ladder["calls"] == []


async def test_precheck_message_alone_too_large(ladder):
    out, err = await tl.precheck_context_window([], "x" * 2000, "m")
    assert err["reason"] == "message_too_large"
    assert err["retryable"] is False
    assert err["actions"] == ["compact_history", "new_session"]
    assert err["estimated_input_tokens"] == 2000 and err["context_window"] == 1000


async def test_precheck_zero_budget_is_model_problem(ladder, monkeypatch):
    from platform_core.agent.loop import overflow

    monkeypatch.setattr(overflow, "usable_tokens", lambda w: 0)
    _, err = await tl.precheck_context_window([], "hello", "m")
    assert err["reason"] == "model_too_small_for_prompt"
    assert err["actions"] == ["switch_model"] and err["retryable"] is False


async def test_precheck_partial_compaction_is_kept_then_trimmed(ladder):
    hist = [Msg("a" * 900)]
    smaller = [Msg("b" * 700)]
    ladder["compact"] = lambda h: (smaller, None)
    trimmed = [Msg("c" * 100)]
    seen = {}

    def trim(h, target):
        seen["input"], seen["target"] = h, target
        return trimmed, 2

    ladder["trim"] = trim
    out, err = await tl.precheck_context_window(hist, "y" * 500, "m", session_id="s")
    assert err is None
    assert seen["input"] == smaller  # partial improvement fed the trimmer
    assert seen["target"] == 500  # budget - incoming
    assert out is trimmed
    assert _kinds(ladder) == ["compact", "trim"]
    kw = ladder["calls"][0][1]
    assert kw["strategy"] == "auto" and kw["force_summarize"] is False
    assert kw["session_id"] == "s" and kw["context_window"] == 1000


async def test_precheck_compaction_that_grows_is_discarded(ladder):
    hist = [Msg("a" * 900)]
    ladder["compact"] = lambda h: ([Msg("z" * 950)], None)
    seen = {}

    def trim(h, t):
        seen["h"] = h
        return [Msg("t" * 10)], 0

    ladder["trim"] = trim
    await tl.precheck_context_window(hist, "y" * 500, "m")
    assert seen["h"] == hist


async def test_precheck_hard_trim_fallback_when_compact_raises(ladder):
    hist = [Msg("a" * 900)]

    def boom(h):
        raise RuntimeError("summarizer down")

    ladder["compact"] = boom
    ladder["trim"] = lambda h, t: ([Msg("t" * 50)], 1)
    out, err = await tl.precheck_context_window(hist, "y" * 500, "m")
    assert err is None and _tokens(out) == 50
    assert _kinds(ladder) == ["compact", "trim"]


async def test_precheck_hard_trim_not_smaller_is_ignored_and_overflow_backstop(ladder):
    hist = [Msg("a" * 900)]
    ladder["trim"] = lambda h, t: ([Msg("q" * 950)], 0)  # larger -> ignored
    out, err = await tl.precheck_context_window(hist, "y" * 500, "m")
    assert out is hist
    assert err["reason"] == "context_overflow" and err["retryable"] is True
    assert err["estimated_input_tokens"] == 1400


async def test_precheck_message_count_forces_summary(ladder):
    ladder["too_many"] = True
    hist = [Msg("a" * 10)]
    await tl.precheck_context_window(hist, "hi", "m")
    assert _kinds(ladder) == ["compact"]  # under budget -> no trim
    assert ladder["calls"][0][1]["force_summarize"] is True


async def test_precheck_empty_history_never_compacts(ladder):
    ladder["too_many"] = True
    await tl.precheck_context_window([], "hi", "m", idle_seconds=10**7)
    assert ladder["calls"] == []


async def test_precheck_idle_checkpoint_when_idle_and_yellow(ladder):
    hist = [Msg("a" * 100)]
    ck = [Msg("s" * 20)]
    ladder["compact"] = lambda h: (ck, None)
    out, err = await tl.precheck_context_window(
        hist, "hi", "m", idle_seconds=13 * 3600, session_id="s"
    )
    assert err is None and out is ck
    assert _kinds(ladder) == ["compact"]  # idle only; under budget afterwards


async def test_precheck_idle_below_threshold_skips_checkpoint(ladder):
    hist = [Msg("a" * 100)]
    await tl.precheck_context_window(hist, "hi", "m", idle_seconds=11 * 3600)
    assert ladder["calls"] == []


async def test_precheck_idle_checkpoint_disabled_at_zero_hours(ladder):
    ladder["idle_hours"] = 0
    await tl.precheck_context_window([Msg("a")], "hi", "m", idle_seconds=10**7)
    assert ladder["calls"] == []


async def test_precheck_idle_green_zone_skips(ladder, monkeypatch):
    from platform_core.agent.loop import zones

    monkeypatch.setattr(zones, "classify_zone", lambda t, b: "green")
    await tl.precheck_context_window([Msg("a")], "hi", "m", idle_seconds=10**7)
    assert ladder["calls"] == []


async def test_precheck_idle_failure_is_swallowed(ladder):
    def boom(h):
        raise RuntimeError("x")

    ladder["compact"] = boom
    hist = [Msg("a" * 100)]
    out, err = await tl.precheck_context_window(hist, "hi", "m", idle_seconds=10**7)
    assert out is hist and err is None


async def test_precheck_internal_failure_degrades_to_no_error(ladder, monkeypatch):
    def boom(m):
        raise RuntimeError("cfg broken")

    monkeypatch.setattr(tl, "_resolve_context_window", boom)
    hist = [Msg("a")]
    assert await tl.precheck_context_window(hist, "hi", "m") == (hist, None)


async def test_precheck_attachments_count_toward_incoming(ladder):
    _, err = await tl.precheck_context_window([], "hi", "m", attachment_parts=[object()] * 200)
    assert err["reason"] == "message_too_large"  # 2000 attachment tokens > 1000


# ── launch_turn ──────────────────────────────────────────────────────────


class FakeStore:
    def __init__(self, forms=None, ts=(1.0, 0.0), team=None):
        self.forms = forms or []
        self.ts = ts
        self.team = team
        self.events: list = []
        self.replaced: list = []
        self.cleared: list = []
        self._db_path = ":memory:"

    def list_pending_for_session(self, sid, kind=None):
        return self.forms

    def get_session_timestamps(self, sid):
        return self.ts

    def replace_history(self, sid, hist, origins=None):
        self.replaced.append((sid, hist, origins))

    def clear_replay(self, sid):
        self.cleared.append(sid)

    def get_team(self, sid):
        return self.team

    def publish(self, sid, ev):
        self.events.append((sid, ev))


class FakeTracker:
    def __init__(self):
        self.started: list = []
        self.done_ids: list = []

    def start(self, **kw):
        self.started.append(kw)
        return "job1"

    def done(self, jid, publish_fn=None):
        self.done_ids.append(jid)


class FakeRunner:
    instances: list = []
    fail_start = False

    def __init__(self, **kw):
        self.kw = kw
        self.enqueued: list = []
        FakeRunner.instances.append(self)

    def start(self):
        from platform_core.server.services.chat_turn_runner import SessionClearingError

        if FakeRunner.fail_start:
            raise SessionClearingError("x")

    def enqueue(self, text, origin="web", chain_only=False):
        self.enqueued.append((text, origin, chain_only))
        return "q1"


@pytest.fixture
def launch(monkeypatch):
    from platform_core.server.services import chat_turn_runner as ctr

    FakeRunner.instances = []
    FakeRunner.fail_start = False
    monkeypatch.setattr(ctr, "ChatTurnRunner", FakeRunner)
    monkeypatch.setattr(ctr, "get_running_turn", lambda sid: None)
    monkeypatch.setattr(ctr, "is_clearing", lambda sid: False)

    async def ok_precheck(hist, *a, **kw):
        return hist, None

    monkeypatch.setattr(tl, "precheck_context_window", ok_precheck)
    monkeypatch.setattr(
        tl, "select_turn_model", lambda **kw: tl.TurnRoutingResult(model_id=kw["model_id"])
    )
    monkeypatch.setattr(tl, "team_followup_messages", lambda *a, **k: [])
    monkeypatch.setattr(
        "platform_core.agent.llm.reasoning_ctx.recall_reasoning", lambda sid: "recalled"
    )
    return ctr


def _session(history=None):
    return SimpleNamespace(id="s1", history=list(history or []), context="ctx", project_id=None)


async def _go(store=None, tracker=None, session=None, **kw):
    store = store or FakeStore()
    tracker = tracker or FakeTracker()
    out = await tl.launch_turn(
        agent=SimpleNamespace(),
        store=store,
        tracker=tracker,
        session=session or _session(),
        publish_job_event=lambda k, d: None,
        **kw,
    )
    return out, store, tracker


async def test_launch_clearing_refused(launch, monkeypatch):
    monkeypatch.setattr(launch, "is_clearing", lambda sid: True)
    out, store, _ = await _go(message="hi")
    assert out.error.startswith("session_clearing")
    assert out.error_payload == {"reason": "session_clearing", "session_id": "s1"}
    assert store.replaced == []


async def test_launch_parked_form_refused(launch):
    out, store, _ = await _go(store=FakeStore(forms=[{"id": 1}]), message="hi")
    assert "parked form" in out.error and out.runner is None
    assert store.replaced == []


async def test_launch_queued_when_turn_active(launch, monkeypatch):
    active = FakeRunner()
    monkeypatch.setattr(launch, "get_running_turn", lambda sid: active)
    out, store, tracker = await _go(message="more", origin="telegram", chain_only=True)
    assert out.queued is True and out.runner is active
    assert active.enqueued == [("more", "telegram", True)]
    assert store.replaced == [] and tracker.started == []


async def test_launch_falls_through_when_enqueue_returns_none(launch, monkeypatch):
    active = FakeRunner()
    active.enqueue = lambda *a, **k: None
    monkeypatch.setattr(launch, "get_running_turn", lambda sid: active)
    out, *_ = await _go(message="hi")
    assert out.queued is False and out.runner is FakeRunner.instances[-1]


async def test_launch_message_too_long(launch):
    out, store, _ = await _go(message="x" * 50_001)
    assert out.error.startswith("Message too long (50,001 characters)")
    assert store.replaced == []


async def test_launch_context_error_folds_actions(launch, monkeypatch):
    payload = {"detail": "Too big.", "actions": ["compact_history"], "reason": "r"}

    async def bad(hist, *a, **kw):
        return hist, payload

    monkeypatch.setattr(tl, "precheck_context_window", bad)
    out, store, _ = await _go(message="hi")
    assert out.error == "Too big. Use /compact to shrink this chat, or /new to start a fresh one."
    assert out.error_payload is payload and store.replaced == []


async def test_launch_context_error_without_compact_action(launch, monkeypatch):
    async def bad(hist, *a, **kw):
        return hist, {"detail": "Switch.", "actions": ["switch_model"]}

    monkeypatch.setattr(tl, "precheck_context_window", bad)
    out, *_ = await _go(message="hi")
    assert out.error == "Switch."


async def test_launch_precheck_gets_idle_seconds_and_provider(launch, monkeypatch):
    seen = {}

    async def spy(hist, message, model_id, **kw):
        seen.update(kw, message=message, model_id=model_id)
        return hist, None

    monkeypatch.setattr(tl, "precheck_context_window", spy)
    agent = SimpleNamespace(_nexus_provider="prov")
    store, tracker = FakeStore(ts=(1.0, 1.0)), FakeTracker()
    await tl.launch_turn(
        agent=agent, store=store, tracker=tracker, session=_session(), message="hi",
        model_id="m1", attachment_parts=["a"], publish_job_event=lambda k, d: None,
    )
    assert seen["provider"] == "prov" and seen["session_id"] == "s1"
    assert seen["attachment_parts"] == ["a"] and seen["model_id"] == "m1"
    assert seen["idle_seconds"] > 1000


async def test_launch_happy_path_persists_and_starts_runner(launch):
    hist = ["h1"]
    out, store, tracker = await _go(
        session=_session(hist), message="hello", origin="web", model_id="m"
    )
    r = FakeRunner.instances[-1]
    assert out.runner is r and out.queued is False and out.pre_turn_history == hist
    (sid, saved, origins), = store.replaced
    assert sid == "s1" and saved[0] == "h1" and saved[1].content == "hello"
    assert origins == [None, "web"]
    assert store.cleared == ["s1"]
    assert tracker.started[0]["type"] == "chat_turn" and tracker.started[0]["label"] == "hello"
    kw = r.kw
    assert kw["message"] == "hello" and kw["context"] == "ctx" and kw["turn_job_id"] == "job1"
    assert kw["reasoning"] == "recalled" and kw["routing"] is None
    assert kw["resume_working_messages"] is None and kw["origin"] == "web"
    assert store._latest_input_mode["s1"] == "text"


async def test_launch_explicit_reasoning_and_voice(launch):
    _, store, _ = await _go(message="hi", reasoning="high", is_voice=True)
    assert FakeRunner.instances[-1].kw["reasoning"] == "high"
    assert FakeRunner.instances[-1].kw["is_voice"] is True
    assert store._latest_input_mode["s1"] == "voice"
    assert store._last_global_input_mode == "voice"


async def test_launch_routing_applied(launch, monkeypatch):
    calls = {}

    def route(**kw):
        calls.update(kw)
        return tl.TurnRoutingResult(model_id="routed", matched_rule="r1", reason="why")

    monkeypatch.setattr(tl, "select_turn_model", route)
    await _go(session=_session(["h"]), message="code this", model_id="orig", origin="api")
    kw = FakeRunner.instances[-1].kw
    assert kw["model_id"] == "routed"
    assert kw["routing"]["model"] == "routed"
    assert calls["history_length"] == 1 and calls["surface"] == "api"
    assert calls["model_id"] == "orig" and calls["session_id"] == "s1"


async def test_launch_routing_failure_keeps_model(launch, monkeypatch):
    def boom(**kw):
        raise RuntimeError("x")

    monkeypatch.setattr(tl, "select_turn_model", boom)
    await _go(message="hi", model_id="orig")
    assert FakeRunner.instances[-1].kw["model_id"] == "orig"


async def test_launch_attachments_persist_multipart(launch):
    from platform_core.agent.llm import ContentPart

    part = ContentPart(kind="image", path="p.png")
    _, store, _ = await _go(message="look", attachment_parts=[part])
    content = store.replaced[0][1][-1].content
    assert [p.kind for p in content] == ["text", "image"] and content[0].text == "look"
    assert FakeRunner.instances[-1].kw["attachment_parts"] == [part]


async def test_launch_attachments_without_text(launch):
    from platform_core.agent.llm import ContentPart

    part = ContentPart(kind="image", path="p.png")
    _, store, _ = await _go(message="", attachment_parts=[part])
    assert store.replaced[0][1][-1].content == [part]


async def test_launch_runner_start_clearing_race(launch):
    FakeRunner.fail_start = True
    out, _, tracker = await _go(message="hi")
    assert out.error.startswith("session_clearing") and out.runner is None
    assert tracker.done_ids == ["job1"]


async def test_launch_team_followups_enqueued_chain_only(launch, monkeypatch):
    monkeypatch.setattr(tl, "team_followup_messages", lambda *a, **k: [f"{tl.TEAM_MARKER}@bob"])
    out, store, _ = await _go(store=FakeStore(team={"mode": "round"}), message="hi")
    assert out.runner.enqueued == [(f"{tl.TEAM_MARKER}@bob", "team", True)]
    (sid, ev), = store.events
    assert ev.kind == "user_enqueued" and ev.data["qid"] == "q1" and ev.data["text"] == "@bob"
