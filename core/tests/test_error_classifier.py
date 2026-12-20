"""Provider error classification helpers and user-facing text."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from platform_core import error_classifier as ec


class Err(Exception):
    def __init__(self, body=None, msg="boom"):
        super().__init__(msg)
        self.body = body


def _body(**err):
    return {"error": err}


@pytest.fixture(autouse=True)
def _utc(monkeypatch):
    monkeypatch.setattr(ec, "_user_tz", lambda: timezone.utc)


# ---- budget --------------------------------------------------------------

@pytest.mark.parametrize("code", ["budget_exceeded", "SPENDING_LIMIT_REACHED", "usage_cap_reached"])
def test_budget_by_code(code):
    assert ec.is_budget_exceeded(Err(_body(code=code)))


def test_budget_by_type_and_message():
    assert ec.is_budget_exceeded(Err(_body(type="budget_exhausted")))
    assert ec.is_budget_exceeded(Err(_body(message="Your credit balance is too low")))


def test_budget_body_as_json_string():
    assert ec.is_budget_exceeded(Err(json.dumps(_body(code="budget_exceeded"))))


@pytest.mark.parametrize("body", [None, "", "not json", "[1]", {}, {"error": "str"}, _body(code="rate_limit")])
def test_not_budget(body):
    assert ec.is_budget_exceeded(Err(body)) is False


def test_budget_detail_trimmed_and_capped():
    assert ec.budget_exceeded_detail(Err(_body(message="  out of money  "))) == "out of money"
    assert len(ec.budget_exceeded_detail(Err(_body(message="x" * 900)))) == 500
    assert ec.budget_exceeded_detail(Err(_body(message="   "))) is None
    assert ec.budget_exceeded_detail(Err(None)) is None


# ---- reset extraction ----------------------------------------------------

def test_reset_extracted_as_utc():
    dt = ec.extract_rate_limit_reset(Err(_body(message="Your limit will reset at 2026-10-15 23:56:50 ok")))
    assert dt == datetime(2026, 10, 15, 23, 56, 50, tzinfo=timezone.utc)


def test_reset_iso_t_separator():
    dt = ec.extract_rate_limit_reset(Err(_body(message="reset at 2026-01-02T03:04:05")))
    assert dt == datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


@pytest.mark.xfail(strict=True, reason="extract_rate_limit_reset: top-level {'message': ...} body is never read; "
                   "body.get('error', {}) returns {} (a dict) so the `else` branch is dead (error_classifier.py:~128)")
def test_reset_from_top_level_message_body():
    dt = ec.extract_rate_limit_reset(Err({"message": "reset at 2026-01-02 03:04:05"}))
    assert dt == datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


@pytest.mark.parametrize("msg", ["no timestamp here", "reset at 2026-13-45 99:99:99"])
def test_reset_absent_or_invalid(msg):
    assert ec.extract_rate_limit_reset(Err(_body(message=msg))) is None


def test_reset_without_body():
    assert ec.extract_rate_limit_reset(Err(None)) is None


# ---- friendly text -------------------------------------------------------

def test_friendly_rate_limit_reset_window_wins():
    reset = (datetime.now(timezone.utc) + timedelta(hours=2, minutes=5)).isoformat()
    txt = ec.friendly_error_text("HTTP 429: {}", "rate_limit", reset)
    assert txt.startswith("Rate limit reached — resets at ")
    assert "in 2h" in txt


def test_friendly_lifts_upstream_message_from_json():
    msg = "The model `foo-9` does not exist or you lack access"
    d = f"HTTP 404: {json.dumps({'error': {'message': msg}})}"
    assert ec.friendly_error_text(d, "model_not_found") == msg


def test_friendly_lifts_message_from_python_repr_and_bytes_wrapper():
    msg = "Quota exhausted for this billing period, sorry"
    d = f"Error code: 429 - {{'error': {{'message': '{msg}', 'x': None}}}}"
    assert ec.friendly_error_text(d, None) == msg
    d2 = f"HTTP 500: b'{json.dumps({'error': {'message': msg}})}'"
    assert ec.friendly_error_text(d2, None) == msg


def test_friendly_short_inner_message_falls_to_banner():
    d = 'HTTP 500: {"error": {"message": "Error"}}'
    assert ec.friendly_error_text(d, "server_error") == ec._REASON_BANNERS["server_error"]


def test_friendly_rate_limit_inner_message_with_reset_is_localised():
    reset = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    d = "HTTP 429: " + json.dumps({"error": {"message": f"Too many requests, limit will reset at {reset}"}})
    out = ec.friendly_error_text(d, "rate_limit")
    assert out.startswith("Rate limit reached — resets at") and "UTC" not in out


def test_friendly_fallbacks():
    assert ec.friendly_error_text("weird", None) == "weird"
    assert ec.friendly_error_text("  ", "nope") == ec._REASON_BANNERS["unknown"]
    assert ec.friendly_error_text("", None) == ec._REASON_BANNERS["unknown"]
    assert ec.friendly_error_text("x", "timeout") == ec._REASON_BANNERS["timeout"]


def test_friendly_bad_reset_iso_ignored():
    assert ec.friendly_error_text("x", "rate_limit", "garbage") == ec._REASON_BANNERS["rate_limit"]


def test_humanize_duration():
    assert ec._humanize_duration(-5) == "0:00"
    assert ec._humanize_duration(75) == "1m 15s"
    assert ec._humanize_duration(3 * 3600 + 7 * 60) == "3h 07m"


def test_cooldown_notice():
    soon = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    assert "the quota resets at" in ec.format_cooldown_notice(soon)
    assert "few minutes" in ec.format_cooldown_notice("")
    assert "few minutes" in ec.format_cooldown_notice("bad")


def test_classify_with_reset_attaches_context(monkeypatch):
    class C:
        reason = ec.FailoverReason.RATE_LIMIT
        error_context: dict = {}

    c = C()
    c.error_context = {}
    monkeypatch.setattr(ec, "classify_api_error", lambda *a, **k: c)
    out = ec.classify_with_reset(Err(_body(message="reset at 2026-10-15 23:56:50")))
    assert out.error_context["rate_limit_reset"].startswith("2026-10-15T23:56:50")


def test_classify_with_reset_skips_non_rate_limit(monkeypatch):
    class C:
        reason = ec.FailoverReason.UNKNOWN if hasattr(ec.FailoverReason, "UNKNOWN") else list(ec.FailoverReason)[0]
        error_context: dict = {}

    c = C()
    c.error_context = {}
    if c.reason == ec.FailoverReason.RATE_LIMIT:
        pytest.skip("no non-rate-limit reason")
    monkeypatch.setattr(ec, "classify_api_error", lambda *a, **k: c)
    ec.classify_with_reset(Err(_body(message="reset at 2026-10-15 23:56:50")))
    assert c.error_context == {}
