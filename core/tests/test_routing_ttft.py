import asyncio
import time
from types import SimpleNamespace

from platform_core.agent.loop.agent import Agent, _StreamTurnState
from platform_core.config_schema import ModelEntry, RoutingFallback


def _agent(models, chain=(), default="a", available=("a", "b")):
    ag = Agent.__new__(Agent)
    ag._sessions = None
    ag._nexus_cfg = SimpleNamespace(
        agent=SimpleNamespace(default_model=default),
        models=models,
        routing=SimpleNamespace(fallback=RoutingFallback(chain=list(chain))),
    )
    ag.__dict__["_provider_registry_obj"] = SimpleNamespace(
        available_model_ids=lambda: list(available)
    )
    ag._context_window_for = lambda m: 0
    ag.restarts = 0

    def _restart(st):
        ag.restarts += 1

    ag._restart_loom_stream = _restart
    return ag


def _st(model="a"):
    st = SimpleNamespace(
        session_id=None,
        model_id=model,
        ctx_window=0,
        _fallback_tried=[],
        ttft_deadline=None,
        restart=False,
        retry_mgr=SimpleNamespace(reset_all=lambda: None, delta_emitted=True),
    )
    return st


def _models(**ttft):
    return [
        ModelEntry(id=i, provider="p", model_name=i, ttft_timeout_s=ttft.get(i, 0.0))
        for i in ("a", "b")
    ]


def test_ttft_seconds_per_model_and_default_off():
    ag = _agent(_models(a=2.5))
    assert ag._ttft_seconds("a") == 2.5
    assert ag._ttft_seconds("b") == 0.0
    assert ag._ttft_seconds(None) == 2.5  # empty id = default model
    assert ag._ttft_seconds("ghost") == 0.0


def test_arm_sets_deadline_only_when_configured():
    ag = _agent(_models(a=2.0))
    st = _st("a")
    ag._arm_ttft(st)
    assert 0 < st.ttft_deadline - time.monotonic() <= 2.0
    st = _st("b")
    ag._arm_ttft(st)
    assert st.ttft_deadline is None


def test_miss_switches_to_next_fallback_and_restarts():
    ag = _agent(_models(a=1.0), chain=["b"])
    st = _st("a")

    async def run():
        return [e async for e in ag._handle_ttft_miss(st)]

    events = asyncio.run(run())
    assert st.model_id == "b" and st.restart is True and ag.restarts == 1
    assert st._fallback_tried == ["b"]
    assert events[0]["reason"] == "model_fallback:b"
    assert "too slow" in events[0]["notice"]


def test_miss_without_fallback_keeps_waiting():
    ag = _agent(_models(a=1.0), chain=["a"], available=("a",))
    st = _st("a")
    st.ttft_deadline = 0.0

    async def run():
        return [e async for e in ag._handle_ttft_miss(st)]

    assert asyncio.run(run()) == []
    assert st.model_id == "a" and st.restart is False and ag.restarts == 0
    assert st.ttft_deadline is None  # spent: no busy loop


def test_model_entry_and_stream_state_defaults():
    assert ModelEntry(id="x", provider="p", model_name="x").ttft_timeout_s == 0.0
    assert "ttft_deadline" in _StreamTurnState.__dataclass_fields__
