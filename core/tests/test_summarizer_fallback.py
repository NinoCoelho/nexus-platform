# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Summarizer: fallback candidates reach their own provider; reasoning-length
empties are retried with a bigger budget."""

from __future__ import annotations

import pytest

from platform_core.agent.llm import ChatResponse
from platform_core.agent.llm.types import StopReason
from platform_core.agent.loop import summarize as sm


class _Prov:
    def __init__(self, name, replies):
        self.name = name
        self.replies = list(replies)
        self.calls: list[tuple[str | None, int]] = []

    async def chat(self, messages, *, model=None, max_tokens=None, tools=None, **kw):
        self.calls.append((model, max_tokens))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _resp(content, stop=StopReason.STOP, reasoning=None):
    return ChatResponse(content=content, stop_reason=stop, reasoning_content=reasoning)


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(sm, "_compact_model", lambda: "")
    yield
    sm.set_model_resolver(None)


async def test_fallback_goes_to_the_candidates_own_provider(monkeypatch):
    turn = _Prov("zai", [_resp("")])
    local = _Prov("local", [_resp("the summary")])
    monkeypatch.setattr(sm, "_default_candidate", lambda: "local/Inkling")
    sm.set_model_resolver(lambda mid: (local, "Inkling") if mid == "local/Inkling" else (_ for _ in ()).throw(KeyError(mid)))

    out = await sm._call_summarizer(turn, "conv", "glm-5.3-flash")

    assert out == "the summary"
    assert [c[0] for c in turn.calls] == ["glm-5.3-flash"]  # never saw "Inkling"
    assert [c[0] for c in local.calls] == ["Inkling"]


async def test_length_with_no_content_retries_with_bigger_budget(monkeypatch):
    turn = _Prov("zai", [_resp("", StopReason.LENGTH, "thinking…"), _resp("ok")])
    monkeypatch.setattr(sm, "_default_candidate", lambda: None)

    out = await sm._call_summarizer(turn, "conv", "glm-5.3-flash")

    assert out == "ok"
    assert [c[1] for c in turn.calls] == [sm._SUMMARY_MAX_TOKENS, sm._SUMMARY_RETRY_MAX_TOKENS]


async def test_plain_empty_is_not_retried(monkeypatch):
    turn = _Prov("zai", [_resp("", StopReason.STOP)])
    monkeypatch.setattr(sm, "_default_candidate", lambda: None)

    assert await sm._call_summarizer(turn, "conv", "m") == ""
    assert len(turn.calls) == 1
