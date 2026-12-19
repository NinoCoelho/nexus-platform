from platform_core.routing.fallback import next_in_chain, reason_triggers_fallback


def test_transient_reasons_never_switch_model():
    for r in ("rate_limit", "overloaded", "timeout"):
        assert reason_triggers_fallback(r, chain_configured=True) is False


def test_model_not_found_always_falls_back():
    assert reason_triggers_fallback("model_not_found", chain_configured=False) is True


def test_billing_and_auth_permanent_are_chain_opt_in():
    for r in ("billing", "auth_permanent"):
        assert reason_triggers_fallback(r, chain_configured=False) is None
        assert reason_triggers_fallback(r, chain_configured=True) is True


def test_unknown_reason_defers_to_heuristics():
    assert reason_triggers_fallback("server_error", chain_configured=True) is None


def test_chain_order_skips_failed_tried_and_unavailable():
    chain = ["a", "b", "c", "d"]
    avail = ["a", "c", "d"]
    assert next_in_chain(chain, current="a", tried=[], available=avail) == "c"
    assert next_in_chain(chain, current="c", tried=["c"], available=avail) == "a"
    assert next_in_chain(chain, current="x", tried=["a", "c"], available=avail) == "d"
    assert next_in_chain(chain, current="x", tried=["a", "c", "d"], available=avail) is None


def test_routing_fallback_chain_roundtrips():
    from platform_core.config_schema import RoutingFallback

    assert RoutingFallback().chain == []
    assert RoutingFallback(chain=["a", "b"]).chain == ["a", "b"]
