# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Google tools on the worker side (the end-to-end behaviour is in server/tests/test_google_ops.py)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from nexus_platform_worker import google_tools as gt


@pytest.fixture
def gateway(monkeypatch):
    """Scripted gateway + approval. ``run(tool, answers, refusal)`` -> (result, ops called, cards)."""

    async def run(tool, args, answers, refusal=None):
        calls, cards = [], []

        class Client:
            def __init__(self, **_kw): ...
            async def __aenter__(self): return self
            async def __aexit__(self, *_a): return None

            async def post(self, url, headers, json):
                op = url.rsplit("/", 1)[1]
                calls.append((op, json))
                return SimpleNamespace(json=lambda: answers.get(op, {"ok": True}), status_code=200)

        from platform_core.connections import openapi_adapter

        async def ask(prompt):
            cards.append(prompt)
            return refusal

        monkeypatch.setattr(gt, "httpx", SimpleNamespace(AsyncClient=Client))
        monkeypatch.setattr(openapi_adapter, "request_approval", ask)
        return json.loads(await gt.make_handler("http://gw", "t", tool)(args)), calls, cards

    return run


def test_every_tool_is_registered_with_an_account_argument() -> None:
    specs = {}
    reg = SimpleNamespace(has=lambda n: n in specs, register=lambda h: specs.setdefault(h._spec.name, h._spec))
    assert gt.register_google_tools(reg, gateway_url="http://gw", instance_token="t")
    assert set(specs) == {"gmail", "gcalendar", "gdrive", "gsheets", "gtasks", "gpeople", "gchat"}
    assert all("account" in s.parameters["properties"] for s in specs.values())
    assert not gt.register_google_tools(reg, gateway_url="http://gw", instance_token="t")


def test_an_unlisted_operation_would_ask_first() -> None:
    assert gt.READ_ONLY_OPS <= {op for acts in gt.ACTIONS.values() for op in acts.values()}
    assert {"gmail_draft", "gchat_send", "gtasks_complete", "gdrive_trash"} <= gt.APPROVAL_OPS


@pytest.mark.asyncio
async def test_the_call_uses_the_account_shown_on_the_card(gateway) -> None:
    out, calls, cards = await gateway("gmail", {"action": "archive", "id": "m1"}, {
        "resolve": {"ok": True, "account": "a@x.com"},
        "gmail_brief": {"ok": True, "messages": [{"found": True, "subject": "Fatura", "from": {"email": "b@x.com"}}]}})
    assert out["ok"] and [c[0] for c in calls] == ["resolve", "gmail_brief", "gmail_archive"]
    assert calls[-1][1] == {"ids": ["m1"], "account": "a@x.com"}
    assert cards[0].startswith("Conta Google: a@x.com") and "Fatura" in cards[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("answers,refusal,ops", [
    ({"resolve": {"ok": False, "code": "account_required", "error": "which?"}}, None, ["resolve"]),
    ({"resolve": {"ok": True, "account": "a@x.com"}, "gcal_get": {"ok": False, "error": "gone"}}, None,
     ["resolve", "gcal_get"]),
    ({"resolve": {"ok": True, "account": "a@x.com"}}, "user said no", ["resolve", "gcal_get"]),
])
async def test_nothing_is_executed_when_a_step_before_it_fails(gateway, answers, refusal, ops) -> None:
    out, calls, _cards = await gateway("gcalendar", {"action": "delete", "id": "E"}, answers, refusal)
    assert out["executed"] is False and [c[0] for c in calls] == ops


@pytest.mark.asyncio
async def test_chat_card_says_when_the_participant_list_is_partial(gateway) -> None:
    target = {"name": "", "members": ["Bia"], "more_members": True}
    _out, _calls, cards = await gateway("gchat", {"action": "send", "space": "spaces/S", "text": "oi"}, {
        "resolve": {"ok": True, "account": "a@x.com"}, "gchat_space": {"ok": True, "target": target}})
    assert "Bia" in cards[0] and "E OUTROS" in cards[0]
