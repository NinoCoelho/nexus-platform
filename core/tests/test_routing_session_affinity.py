import pytest

from platform_core.routing import session_state
from platform_core.routing.auto import AutoCandidate, apply_session_affinity

C = [
    AutoCandidate("fast1", "m-fast", "fast", 128000),
    AutoCandidate("bal1", "m-bal", "balanced", 128000),
    AutoCandidate("heavy1", "m-heavy", "heavy", 128000),
    AutoCandidate("heavy2", "m-heavy2", "heavy", 128000),
]


def _apply(picked, bound, **kw):
    return apply_session_affinity(
        signal=kw.pop("signal", "quick"),
        picked=picked,
        reason="r",
        bound=bound,
        candidates=kw.pop("candidates", C),
        **kw,
    )


def test_no_binding_keeps_pick():
    assert _apply("fast1", None) == ("fast1", "r", False)


def test_never_downgrades_tier():
    model, _, kept = _apply("fast1", "heavy1")
    assert (model, kept) == ("heavy1", True)


def test_upgrade_wins():
    assert _apply("heavy1", "fast1")[0] == "heavy1"


def test_same_tier_sticks_to_bound_model():
    assert _apply("heavy2", "heavy1")[0] == "heavy1"


def test_bound_model_gone_or_excluded_falls_back_to_pick():
    assert _apply("fast1", "heavy1", exclude=["heavy1"])[0] == "fast1"
    assert _apply("fast1", "heavy1", candidates=C[:2])[0] == "fast1"


def test_budget_demotion_not_overridden():
    out = apply_session_affinity(
        signal="quick", picked="fast1", reason="daily spend $9 ≥ budget $5",
        bound="heavy1", candidates=C,
    )
    assert out[0] == "fast1" and out[2] is False


def test_too_small_window_not_kept():
    small = [AutoCandidate("heavy1", "m", "heavy", 8000), C[0]]
    assert _apply("fast1", "heavy1", candidates=small, estimated_input_tokens=50000)[0] == "fast1"


def test_state_bind_get_drop_ttl():
    session_state.clear()
    session_state.bind("s", "m1", now=0)
    assert session_state.get("s", now=10) == "m1"
    session_state.drop_if("s", "other")
    assert session_state.get("s", now=10) == "m1"
    session_state.drop_if("s", "m1")
    assert session_state.get("s", now=10) is None
    session_state.bind("s", "m1", now=0)
    assert session_state.get("s", now=session_state.TTL_SECONDS + 1) is None


def test_state_is_bounded():
    session_state.clear()
    for i in range(session_state.MAX_SESSIONS + 5):
        session_state.bind(f"s{i}", "m", now=0)
    assert session_state.get("s0", now=1) is None
    assert session_state.get(f"s{session_state.MAX_SESSIONS + 4}", now=1) == "m"
    session_state.clear()


def test_forget_resets_binding_so_downgrade_is_allowed():
    session_state.clear()
    session_state.bind("s", "heavy1", now=0)
    assert _apply("fast1", session_state.get("s", now=1))[0] == "heavy1"
    session_state.forget("s")
    assert _apply("fast1", session_state.get("s", now=1))[0] == "fast1"


@pytest.mark.asyncio
async def test_slash_clear_forgets_binding():
    from platform_core.server.routes.chat_slash import handle_clear

    class Store:
        def replace_history(self, *a, **k):
            pass

    session_state.bind("sc", "heavy1")
    async for _ in handle_clear(
        store=Store(), session_id="sc", pre_turn_history=[], user_message="/clear"
    ):
        pass
    assert session_state.get("sc") is None


def test_affinity_setting_auto_follows_gateway_presence(monkeypatch):
    for var in ("NEXUS_PLATFORM_GATEWAY_URL", "NEXUS_INSTANCE_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    assert session_state.affinity_enabled("auto") is True  # standalone worker
    monkeypatch.setenv("NEXUS_PLATFORM_GATEWAY_URL", "http://gw")
    assert session_state.affinity_enabled("auto") is True  # url alone is not a spawned worker
    monkeypatch.setenv("NEXUS_INSTANCE_TOKEN", "t")
    assert session_state.affinity_enabled("auto") is False  # gateway owns the ratchet
    assert session_state.affinity_enabled("on") is True
    assert session_state.affinity_enabled("off") is False


def test_session_affinity_config_accepts_legacy_booleans():
    from platform_core.config_schema import AutoRoutingConfig

    assert AutoRoutingConfig().session_affinity == "auto"
    assert AutoRoutingConfig(session_affinity=True).session_affinity == "on"
    assert AutoRoutingConfig(session_affinity=False).session_affinity == "off"
