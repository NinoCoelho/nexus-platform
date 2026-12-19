# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""hook_event do satélite → worker: validação, flag de grupo, rate limit, mapeamento de status."""

from __future__ import annotations

import base64
import json

import pytest

from nexus_platform_server import relay
from nexus_platform_server.relay import RelayHub

HID = "a" * 32


class _Store:
    def __init__(self, can_workflows: bool = True) -> None:
        self.plan = {"flags_json": json.dumps({"can_workflows": can_workflows})}

    def get_user(self, uid):
        return {"id": uid, "plan_id": "p"} if uid == "u1" else None

    def get_plan(self, pid):
        return self.plan

    def touch_device(self, _):
        pass


class _WS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))


def _hub(store=None, forwarder=None):
    hub = RelayHub([], store or _Store())
    hub._user_of["dev1"] = "u1"
    hub.set_hook_forwarder(forwarder)
    return hub


def _frame(**kw):
    return {"type": "hook_event", "hook": "deploy", "hook_id": HID,
            "payload_b64": base64.b64encode(b"{}").decode(), **kw}


async def _run(hub, frame):
    ws = _WS()
    await hub._handle_hook_event("dev1", frame, ws)
    (ack,) = ws.sent
    assert ack["type"] == "hook_ack" and ack["hook_id"] == frame.get("hook_id", "")
    return ack


async def test_accepted_forwards_device_derived_source():
    seen = {}

    async def fwd(uid, body):
        seen.update(uid=uid, body=body)
        return 202

    ack = await _run(_hub(forwarder=fwd), _frame(source="satellite:spoofed"))
    assert ack["status"] == "accepted"
    assert seen["uid"] == "u1"
    assert seen["body"]["source"] == "satellite:dev1"  # never from the frame
    assert seen["body"]["idempotency_key"] == HID


@pytest.mark.parametrize("bad", [{"hook": "Bad Name"}, {"hook_id": "xyz"}])
async def test_bad_names_are_rejected(bad):
    async def fwd(*_):
        raise AssertionError("must not reach the worker")

    ack = await _run(_hub(forwarder=fwd), _frame(**bad))
    assert ack["status"] == "rejected" and ack["code"] == "bad_hook"


async def test_oversize_rejected():
    big = "A" * (relay.HOOK_MAX_B64 + 1)
    ack = await _run(_hub(forwarder=None), _frame(payload_b64=big))
    assert ack["status"] == "rejected" and ack["code"] == "payload_too_large"


async def test_group_without_workflows_is_rejected():
    ack = await _run(_hub(_Store(can_workflows=False)), _frame())
    assert ack["status"] == "rejected" and ack["code"] == "feature_disabled"


@pytest.mark.parametrize("status,expect", [(200, "accepted"), (403, "rejected"), (422, "rejected"), (503, "retry")])
async def test_worker_status_mapping(status, expect):
    async def fwd(*_):
        return status

    assert (await _run(_hub(forwarder=fwd), _frame()))["status"] == expect


async def test_worker_down_is_retry_not_loss():
    async def fwd(*_):
        raise ConnectionError("worker down")

    ack = await _run(_hub(forwarder=fwd), _frame())
    assert ack["status"] == "retry" and ack["code"] == "worker_unavailable"


async def test_no_forwarder_and_rate_limit_are_retry(monkeypatch):
    assert (await _run(_hub(forwarder=None), _frame()))["status"] == "retry"
    monkeypatch.setattr(relay, "HOOK_RATE_PER_MIN", 2)

    async def fwd(*_):
        return 202

    hub = _hub(forwarder=fwd)
    assert [(await _run(hub, _frame()))["status"] for _ in range(3)] == ["accepted", "accepted", "retry"]
