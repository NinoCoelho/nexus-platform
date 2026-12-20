# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Characterization of `RelayHub.handle_incoming` per frame kind (wire protocol)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from nexus_platform_server.relay import PROTOCOL_VERSION, RelayHub


class _Store:
    def __init__(self) -> None:
        self.status: list[tuple[str, str]] = []
        self.parked: dict[str, dict[str, Any]] = {}
        self.hello: list[dict[str, Any]] = []
        self.sensors: list[Any] = []

    def get_pending_op_by_call_id(self, call_id: str):
        return self.parked.get(call_id)

    def set_pending_op_status(self, op_id: str, status: str, result: str | None = None) -> None:
        self.status.append((op_id, status))

    def update_device_hello(self, device_id: str, **kw: Any) -> None:
        self.hello.append({"device_id": device_id, **kw})

    def update_device_sensors(self, device_id: str, sensors: Any) -> None:
        self.sensors.append((device_id, sensors))

    def expire_old_pending(self, _cutoff: str) -> None:
        pass

    def queued_pending_ops_for_device(self, user_id: str, device_id: str) -> list:
        return []

    def touch_device(self, _: str) -> None:
        pass


class _WS:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))


def _hub() -> tuple[RelayHub, _Store, _WS]:
    store = _Store()
    hub = RelayHub(["terminal"], store)
    hub._user_of["d1"] = "u1"
    return hub, store, _WS()


async def _send(hub: RelayHub, ws: _WS, frame: Any, *, raw: str | None = None) -> None:
    if raw is None:
        raw = json.dumps(frame)
    await hub.handle_incoming("d1", raw, ws)  # type: ignore[arg-type]


def _f(type_: str, **kw: Any) -> dict[str, Any]:
    return {"protocol_version": PROTOCOL_VERSION, "type": type_, **kw}


async def test_non_json_and_non_object_frames_are_bad_frame() -> None:
    hub, _, ws = _hub()
    await _send(hub, ws, None, raw="{nope")
    await _send(hub, ws, None, raw="[1]")
    assert [m["code"] for m in ws.sent] == ["bad_frame", "bad_frame"]
    assert all(m["type"] == "error" for m in ws.sent)


async def test_protocol_mismatch_is_rejected_before_dispatch() -> None:
    hub, _, ws = _hub()
    await _send(hub, ws, {"type": "ping", "protocol_version": 99})
    assert [m["code"] for m in ws.sent] == ["protocol_mismatch"]


async def test_ping_answers_pong_and_pong_progress_unknown_are_silent() -> None:
    hub, _, ws = _hub()
    await _send(hub, ws, _f("ping"))
    assert [m["type"] for m in ws.sent] == ["pong"]
    for t in ("pong", "tool_progress", "never_heard_of_it"):
        await _send(hub, ws, _f(t))
    assert len(ws.sent) == 1


async def test_tool_result_resolves_pending_future_and_parked_op() -> None:
    hub, store, ws = _hub()
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    hub._pending["c1"] = fut
    store.parked["c1"] = {"op_id": "op9"}
    frame = _f("tool_result", call_id="c1", ok=True)
    await _send(hub, ws, frame)
    assert fut.result() == frame and "c1" not in hub._pending
    assert store.status == [("op9", "executed")]


async def test_pending_ack_decisions_map_to_op_status() -> None:
    hub, store, ws = _hub()
    for decision in ("executing", "rejected", "deferred", "other"):
        await _send(hub, ws, _f("pending_ack", op_id="o1", decision=decision))
    assert store.status == [("o1", "delivered"), ("o1", "rejected"), ("o1", "queued")]


async def test_away_state_is_sanitized_and_stored() -> None:
    hub, _, ws = _hub()
    await _send(hub, ws, _f("away_state", active=True, until="x" * 99, apps=["a" * 200, 3]))
    st = hub._away["d1"]
    assert st["active"] is True and len(st["until"]) == 40
    assert st["apps"] == ["a" * 100, "3"]
    await _send(hub, ws, _f("away_state", active="yes", apps="nope"))
    assert hub._away["d1"] == {"active": False, "until": None, "apps": []}


async def test_hello_sends_ack_then_catalog_in_order() -> None:
    hub, store, ws = _hub()
    await _send(hub, ws, _f("hello", os="macos", hostname="h", app_version=""))
    assert [m["type"] for m in ws.sent][0] == "hello_ack"
    assert ws.sent[0]["pending_count"] == 0
    assert ws.sent[0]["supported_protocol_versions"] == [PROTOCOL_VERSION]
    assert [m["type"] for m in ws.sent] == ["hello_ack", "catalog"]
    assert [t["name"] for t in ws.sent[1]["tools"]] == ["terminal"]
    assert store.hello[0]["os_name"] == "macos" and store.sensors == [("d1", [])]


async def test_hello_from_outdated_app_adds_upgrade_required_after_ack() -> None:
    hub, _, ws = _hub()
    await _send(hub, ws, _f("hello", app_version="0.0.1", msg_id="m1"))
    assert [m["type"] for m in ws.sent] == ["hello_ack", "error", "catalog"]
    assert ws.sent[1]["code"] == "upgrade_required" and ws.sent[1]["in_reply_to"] == "m1"
