# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Characterization of `chat_completions` (attempt ladder + accounting).

Pins behaviour that other suites do not assert: first-attempt success and
what is billed, non-retryable errors surfacing verbatim, exhausted attempts,
streaming usage accounting / release paths and the quota-exceeded gate.
Written BEFORE splitting the function — must stay green across the refactor."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_naie_reliability import SIMPLE, _call, _ladder, _Up
from test_models_router import _LLMRequest

from nexus_platform_server.llm_proxy import (
    ATTEMPTS_HEADER,
    COST_HEADER,
    MODEL_HEADER,
    chat_completions,
)


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")


def _decisions(p: SimpleNamespace) -> list[dict[str, Any]]:
    cur = p.store._conn.execute(
        "SELECT status, http_status, attempts, model, fallback_used, cost_actual_usd"
        " FROM routing_decisions ORDER BY rowid"
    )
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


async def test_first_attempt_success_bills_real_usage(tmp_path: Path) -> None:
    up = _Up()
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 200 and up.models == ["primary"]
    assert r.headers[ATTEMPTS_HEADER] == "1" and r.headers[MODEL_HEADER] == "primary"
    assert COST_HEADER in r.headers
    (rec,) = p.quota.reconciled
    assert (rec["input_tokens"], rec["output_tokens"]) == (10, 20)  # from upstream usage
    assert rec["actual"] == pytest.approx(10 / 1e6 * 1.0 + 20 / 1e6 * 1.0)
    assert rec["model"] == "primary" and p.quota.released == []
    (d,) = _decisions(p)
    assert (d["status"], d["http_status"], d["attempts"], d["fallback_used"]) == ("ok", 200, 1, 0)


async def test_retryable_error_falls_back_and_bills_the_fallback(tmp_path: Path) -> None:
    up = _Up(dead=("primary",))
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 200 and up.models[:3] == ["primary", "primary", "backup"]
    assert r.headers[ATTEMPTS_HEADER] == "3" and r.headers[MODEL_HEADER] == "backup"
    assert [x["model"] for x in p.quota.reconciled] == ["backup"] and p.quota.released == []
    # reservation (est of the ORIGINAL request) is the one reconciled
    assert p.quota.reconciled[0]["est"] == p.quota.reserved[0][2]
    (d,) = _decisions(p)
    assert d["fallback_used"] == 1 and d["attempts"] == 3 and d["model"] == "backup"


async def test_non_retryable_error_surfaces_verbatim_and_releases(tmp_path: Path) -> None:
    up = _Up(dead=("primary",), status=400)
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 400 and json.loads(r.body) == {"error": "boom"}
    assert up.models == ["primary"] and r.headers[ATTEMPTS_HEADER] == "1"
    assert p.quota.reconciled == [] and len(p.quota.released) == 1
    (d,) = _decisions(p)
    assert (d["status"], d["http_status"], d["cost_actual_usd"]) == ("error", 400, None)


async def test_attempts_exhausted_returns_last_error_and_releases(tmp_path: Path) -> None:
    up = _Up(dead=("primary", "backup", "strong"), status=503)
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 503 and len(up.models) == 4
    assert r.headers[ATTEMPTS_HEADER] == "4"
    assert p.quota.reconciled == [] and len(p.quota.released) == 1
    (d,) = _decisions(p)
    assert (d["status"], d["http_status"], d["attempts"]) == ("error", 503, 4)


async def test_streaming_passthrough_reconciles_stream_usage(tmp_path: Path) -> None:
    up = _Up()
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None, stream=True)
    assert r.status_code == 200 and r.media_type == "text/event-stream"
    assert r.headers["cache-control"] == "no-store" and r.headers[ATTEMPTS_HEADER] == "1"
    (rec,) = p.quota.reconciled
    assert (rec["input_tokens"], rec["output_tokens"]) == (1, 1)
    assert p.quota.released == [] and _decisions(p)[0]["status"] == "ok"


async def test_streaming_failure_before_first_chunk_is_released(tmp_path: Path) -> None:
    up = _Up(dead=("primary", "backup", "strong"), status=500)
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None, stream=True)
    assert r.status_code == 500 and len(up.models) == 4
    assert p.quota.reconciled == [] and len(p.quota.released) == 1
    assert _decisions(p)[0]["status"] == "error"


async def test_streaming_client_abort_releases_and_is_recorded(tmp_path: Path) -> None:
    up = _Up()
    p = _ladder(tmp_path, up)
    req = _llm_request(p, {"messages": SIMPLE, "model": "auto", "stream": True})
    resp = await chat_completions(req)
    assert resp.status_code == 200
    it = resp.body_iterator.__aiter__()
    await it.__anext__()  # first chunk only, then the client goes away
    await it.aclose()
    assert p.quota.reconciled == [] and len(p.quota.released) == 1
    assert _decisions(p)[0]["status"] == "client_abort"


async def test_quota_exceeded_is_402_and_never_calls_upstream(tmp_path: Path) -> None:
    up = _Up()
    p = _ladder(tmp_path, up)
    p.quota.check_and_reserve = lambda *a, **k: SimpleNamespace(
        allowed=False, gate="daily", resets_left=3
    )
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 402 and up.models == []
    err = json.loads(r.body)["error"]
    assert err["code"] == "quota_exceeded" and err["detail"] == {"gate": "daily", "resets_left": 3}
    assert "daily gate" in err["message"] and "resets left: 3" in err["message"]
    assert p.quota.reconciled == [] and p.quota.released == []


async def test_invalid_json_body_is_400(tmp_path: Path) -> None:
    p = _ladder(tmp_path, _Up())
    req = _llm_request(p, ["not", "a", "dict"])
    r = await chat_completions(req)
    assert r.status_code == 400 and json.loads(r.body)["error"]["code"] == "invalid_request_error"


def _llm_request(p: SimpleNamespace, body: Any):
    return _LLMRequest(p, body, token="tok-1")

