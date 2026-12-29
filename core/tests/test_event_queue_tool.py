# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The agent's event_queue tool: what it asks the gateway, and when it asks the user."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from platform_core.agent.context import UNATTENDED
from platform_core.agent.injection_guard import is_risky
from platform_core.connections import openapi_adapter
from platform_core.tools.event_queue_tool import handle_event_queue_tool
from platform_core.workflows.service import CURRENT_RUN

SVC = lambda: SimpleNamespace(allowed=lambda: True)  # noqa: E731


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("NEXUS_PLATFORM_GATEWAY_URL", "http://gateway")
    monkeypatch.setenv("NEXUS_INSTANCE_TOKEN", "tok")
    state = SimpleNamespace(ids=["a", "b"], answer="Yes", cards=[], posts=[])

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer tok"
        if request.method == "GET":
            return httpx.Response(200, json={"items": [], "states": {}, "blocks": []})
        body = json.loads(request.content)
        state.posts.append((request.url.path, body))
        if body.get("dry_run"):
            return httpx.Response(200, json={"count": len(state.ids), "ids": state.ids, "breakdown": [
                {"workflow_id": "intake", "reason": "truncated", "count": len(state.ids)}]})
        return httpx.Response(200, json={"count": len(body["ids"])})

    async def invoke(args):
        state.cards.append(args["prompt"])
        return SimpleNamespace(answer=state.answer, timed_out=False)

    monkeypatch.setattr(openapi_adapter, "_APPROVER", SimpleNamespace(invoke=invoke))

    async def call(**args):
        return json.loads(await handle_event_queue_tool(args, SVC, transport=httpx.MockTransport(handler)))

    state.call = call
    return state


async def test_more_than_one_entry_asks_and_acts_on_what_was_shown(env) -> None:
    got = await env.call(action="retry", state="failed")
    assert got == {"ok": True, "count": 2}
    assert "intake: truncated x 2" in env.cards[0]
    path, done = env.posts[-1]
    assert path == "/internal/event-queue/retry" and done["ids"] == ["a", "b"] and "state" not in done
    assert done["unattended"] is False


async def test_declined_changes_nothing(env) -> None:
    env.answer = "No"
    got = await env.call(action="discard", ids=["a", "b"])
    assert got["ok"] is False and [b.get("dry_run") for _p, b in env.posts] == [True]


async def test_one_entry_needs_no_card(env) -> None:
    env.ids = ["a"]
    assert (await env.call(action="retry", ids=["a"]))["count"] == 1
    assert env.cards == []


@pytest.mark.parametrize("in_workflow", [True, False])
async def test_nobody_watching_means_no_card_and_the_limits(env, in_workflow) -> None:
    var, value = (CURRENT_RUN, ("nightly", 0)) if in_workflow else (UNATTENDED, True)
    token = var.set(value)
    try:
        assert (await env.call(action="retry", state="failed", fresh=True))["ok"]
    finally:
        var.reset(token)
    done = env.posts[-1][1]
    assert env.cards == [] and done["unattended"] is True and done["fresh"] is False
    assert done["caller_workflow"] == ("nightly" if in_workflow else None)


async def test_retry_without_a_selection_is_refused(env) -> None:
    assert (await env.call(action="retry"))["ok"] is False and env.posts == []


async def test_unavailable_without_a_gateway_or_the_flag(env, monkeypatch) -> None:
    off = json.loads(await handle_event_queue_tool({"action": "list"}, lambda: SimpleNamespace(allowed=lambda: False)))
    assert "can_workflows" in off["error"]
    monkeypatch.delenv("NEXUS_INSTANCE_TOKEN")
    assert "no gateway" in (await env.call(action="list"))["error"]


def test_guard_leaves_listing_free_after_untrusted_content() -> None:
    assert not is_risky("event_queue", {"action": "list"})
    assert is_risky("event_queue", {"action": "retry"}) and is_risky("event_queue", {"action": "discard"})
