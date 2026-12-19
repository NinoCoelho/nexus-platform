# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The chat reasoning level becomes the X-Nexus-Reasoning header (intent only;
the gateway resolves it per upstream)."""

from __future__ import annotations

import asyncio

import pytest

from platform_core.agent.llm.auth import StaticBearerAuth
from platform_core.agent.llm.openai import OpenAIProvider
from platform_core.agent.llm.reasoning_ctx import CURRENT_REASONING, normalize_reasoning
from platform_core.server.schemas import ChatRequest


@pytest.mark.parametrize(
    "raw,expected",
    [("high", "high"), ("HIGH", "high"), (" Max ", "max"), ("auto", "auto"), ("off", "off"),
     ("ultra", None), ("", None), (None, None), (3, None)],
)
def test_normalize_reasoning(raw, expected):
    assert normalize_reasoning(raw) == expected


def test_chat_request_accepts_inference():
    req = ChatRequest(message="oi", inference={"reasoning": "Medium", "outra": 1})
    assert req.inference == {"reasoning": "medium"}
    assert req.reasoning == "medium"


@pytest.mark.parametrize("inference", [{"reasoning": "ultra"}, {"x": 1}, "high", [], None])
def test_chat_request_drops_invalid_inference(inference):
    req = ChatRequest(message="oi", inference=inference)
    assert req.inference is None
    assert req.reasoning is None


def test_chat_request_without_inference():
    assert ChatRequest(message="oi").reasoning is None


def _headers() -> dict[str, str]:
    provider = OpenAIProvider(base_url="http://localhost:1/v1", auth=StaticBearerAuth("k"), model="m")
    return asyncio.run(provider._request_headers())


def test_header_absent_by_default():
    assert "X-Nexus-Reasoning" not in _headers()


def test_header_present_when_set():
    token = CURRENT_REASONING.set("high")
    try:
        assert _headers()["X-Nexus-Reasoning"] == "high"
    finally:
        CURRENT_REASONING.reset(token)
