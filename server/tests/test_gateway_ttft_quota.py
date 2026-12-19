"""Gateway ladder: first-token (TTFT) deadline and quota-aware fallback.

Reuses the hermetic harness of test_naie_reliability (real store + MockTransport
upstream, failures injected by upstream model name)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from nexus_platform_server.config import ModelEntry
from nexus_platform_server.escalation import (
    FALLBACK,
    QUOTA,
    SAME_MODEL_RETRY,
    TRANSIENT,
    TTFT,
    Attempt,
    retriable_failure,
    retry_class,
    should_skip,
)
from nexus_platform_server.llm_proxy import ATTEMPTS_HEADER
from test_naie_reliability import SIMPLE, _call, _ladder, _Up


@pytest.fixture(autouse=True)
def _upstream_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")


# ── pure rules ───────────────────────────────────────────────────────────────


def test_retry_class_table() -> None:
    assert retry_class(None) == TRANSIENT
    assert retry_class(503) == TRANSIENT and retry_class(429, b"slow down") == TRANSIENT
    assert retry_class(402) == QUOTA
    assert retry_class(429, b'{"error":{"code":"insufficient_quota"}}') == QUOTA  # before rate limit
    assert retry_class(400, b"Your credit balance is too low") == QUOTA
    assert retry_class(403, b"key limit exceeded") == QUOTA
    assert retry_class(400, b"bad json") is None
    assert retry_class(401) is None and retry_class(404) is None
    assert retriable_failure(402) and not retriable_failure(400, b"nope")


def _m(name: str, provider: str = "") -> ModelEntry:
    return ModelEntry(
        name=name, base_url="http://x", api_key_env="", upstream_model=name, provider_id=provider
    )


def test_should_skip_rules() -> None:
    same = Attempt(_m("p"), None, SAME_MODEL_RETRY)
    other_provider = Attempt(_m("f", "B"), None, FALLBACK)
    same_provider = Attempt(_m("f2", "A"), None, FALLBACK)
    failed = _m("p", "A")
    assert not should_skip(same, None, failed)
    assert not should_skip(same, TRANSIENT, failed)  # plain transient: retry is the point
    assert should_skip(same, QUOTA, failed) and should_skip(same, TTFT, failed)
    assert should_skip(same_provider, QUOTA, failed)  # same account
    assert not should_skip(other_provider, QUOTA, failed)
    assert not should_skip(same_provider, TTFT, failed)  # stalled model, not the account


# ── quota through the ladder ─────────────────────────────────────────────────


class _QuotaUp(_Up):
    """Dead models answer `status` with a quota body."""

    def _handle(self, request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content)
        if body["model"] in self.dead:
            self.bodies.append(body)
            return httpx.Response(self.status, json={"error": {"message": "credit balance is too low"}})
        return super()._handle(request)


@pytest.mark.parametrize("status", [402, 400, 403])
async def test_quota_skips_same_model_retry_and_falls_back(tmp_path: Path, status: int) -> None:
    up = _QuotaUp(dead=("primary",), status=status)
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 200
    assert up.models == ["primary", "backup"]  # no second call to the broke model
    assert r.headers[ATTEMPTS_HEADER] == "2"


async def test_plain_400_still_goes_to_client(tmp_path: Path) -> None:
    up = _Up(dead=("primary",), status=400)
    p = _ladder(tmp_path, up)
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 400 and up.models == ["primary"]


# ── TTFT ─────────────────────────────────────────────────────────────────────


class _StallUp(_Up):
    """`stall_headers`: never answers in time; `stall_body`: 200 headers at once
    but the first chunk never comes."""

    def __init__(self, stall_headers=(), stall_body=(), **kw: Any) -> None:
        super().__init__(**kw)
        self.stall_headers = set(stall_headers)
        self.stall_body = set(stall_body)

    def client(self) -> httpx.AsyncClient:
        async def handler(request: httpx.Request) -> httpx.Response:
            import json

            model = json.loads(request.content)["model"]
            if model in self.stall_headers:
                self.bodies.append({"model": model})
                await asyncio.sleep(30)
            if model in self.stall_body:
                self.bodies.append({"model": model})

                async def gen():
                    await asyncio.sleep(30)
                    yield b"data: [DONE]\n\n"

                return httpx.Response(
                    200, headers={"content-type": "text/event-stream"}, content=gen()
                )
            return self._handle(request)

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def _stream(p: Any):
    return await _call(p, SIMPLE, session=None, stream=True)


@pytest.mark.parametrize("where", ["stall_headers", "stall_body"])
async def test_ttft_miss_moves_to_fallback_without_retrying_same_model(
    tmp_path: Path, where: str
) -> None:
    up = _StallUp(**{where: ("primary",)})
    p = _ladder(tmp_path, up)
    p.config.ttft_timeout_s = 0.2
    r = await _stream(p)
    assert r.status_code == 200
    assert up.models == ["primary", "backup"]
    assert r.headers[ATTEMPTS_HEADER] == "2"
    assert p.quota.reconciled[0]["model"] == "backup"  # the fallback's stream was settled


async def test_ttft_everything_stalled_is_504(tmp_path: Path) -> None:
    up = _StallUp(stall_body=("primary", "backup", "strong"))
    p = _ladder(tmp_path, up)
    p.config.ttft_timeout_s = 0.1
    r = await _stream(p)
    assert r.status_code == 504 and len(p.quota.released) == 1
    assert up.models == ["primary", "backup", "strong"]  # one stalled call per model


async def test_ttft_off_by_default_does_not_cut_a_slow_stream(tmp_path: Path) -> None:
    class _Slow(_Up):
        def client(self) -> httpx.AsyncClient:
            async def handler(request: httpx.Request) -> httpx.Response:
                await asyncio.sleep(0.3)
                return self._handle(request)

            return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    up = _Slow()
    p = _ladder(tmp_path, up)
    assert p.config.ttft_timeout_s == 0
    r = await _stream(p)
    assert r.status_code == 200 and up.models == ["primary"]


async def test_ttft_healthy_stream_replays_first_chunk(tmp_path: Path) -> None:
    """The probe reads the first chunk; the usage lives IN that chunk, so settling
    with the real token counts proves it was handed back to the client stream."""
    up = _Up()
    p = _ladder(tmp_path, up)
    p.config.ttft_timeout_s = 5.0
    r = await _stream(p)
    assert r.status_code == 200 and up.models == ["primary"]
    rec = p.quota.reconciled[0]
    assert rec["model"] == "primary"
    assert (rec["input_tokens"], rec["output_tokens"]) == (1, 1)
