# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Multi-satellite: identity (alias/tags/default), target choice and per-device queue."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_terminal_sandbox import _dispatch, _serve, _user

from nexus_platform_server.relay import _now_iso
from nexus_platform_server.relay import (
    AmbiguousTarget,
    TargetNotFound,
    TargetOffline,
)
from nexus_platform_server.security import sha256_hex


def _pair(app, uid: str, device_id: str, name: str, *, online: bool) -> None:
    """Paired satellite (row in `devices` + alias) and, if `online`, connected."""
    platform = app.state.platform
    platform.store.create_device(device_id, uid, name, "satellite", sha256_hex(device_id))
    platform.store.touch_device(device_id)
    platform.store.assign_alias(uid, device_id, name)
    if online:
        platform.relay_hub._user_of[device_id] = uid
        platform.relay_hub._conns[device_id] = SimpleNamespace(device=device_id)


def _fake_satellites(app) -> list[tuple[str, dict]]:
    """Replaces the hub's `_send`: records where each tool_call went and replies ok."""
    hub = app.state.platform.relay_hub
    sent: list[tuple[str, dict]] = []

    async def _send(ws, frame):
        data = json.loads(frame)
        if data["type"] != "tool_call":
            return
        sent.append((ws.device, data))
        hub._pending[data["call_id"]].set_result(
            {"ok": True, "call_id": data["call_id"], "result": {"stdout": ws.device}}
        )

    hub._send = _send  # type: ignore[method-assign]
    return sent


async def test_resolve_target_rules(tmp_path: Path):
    app, server, _ = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        hub = app.state.platform.relay_hub
        assert hub.resolve_target(uid, None) is None  # nada pareado/conectado

        _pair(app, uid, "dev-a", "Laptop", online=True)
        assert hub.resolve_target(uid, None) == "dev-a"  # 1 online

        _pair(app, uid, "dev-b", "Srv Prod", online=True)
        with pytest.raises(AmbiguousTarget) as exc:
            hub.resolve_target(uid, None)
        assert "laptop" in exc.value.message and "srv-prod" in exc.value.message

        assert hub.resolve_target(uid, "srv-prod") == "dev-b"  # alias
        assert hub.resolve_target(uid, "DEV-A") == "dev-a"  # device_id, case-insensitive

        app.state.platform.store.update_device_profile(uid, "dev-b", is_default=True)
        assert hub.resolve_target(uid, None) == "dev-b"  # default breaks the tie

        with pytest.raises(TargetNotFound):
            hub.resolve_target(uid, "nope")

        _pair(app, uid, "dev-c", "NAS", online=False)
        with pytest.raises(TargetOffline):
            hub.resolve_target(uid, "nas")
        assert hub.resolve_target(uid, "nas", allow_offline=True) == "dev-c"  # park
    finally:
        server.should_exit = True


async def test_other_users_device_is_indistinguishable_from_missing(tmp_path: Path):
    app, server, _ = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        other = app.state.platform.auth.create_user("o@x.com", "pw123456", role="user", plan_id=None)
        _pair(app, str(other["id"]), "dev-x", "Secret", online=True)
        with pytest.raises(TargetNotFound):
            app.state.platform.relay_hub.resolve_target(uid, "secret")
        assert app.state.platform.relay_hub.resolve_target(uid, None) is None
    finally:
        server.should_exit = True


async def test_dispatch_routes_by_target_and_reports_executed_on(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        _pair(app, uid, "dev-a", "Laptop", online=True)
        _pair(app, uid, "dev-b", "Srv Prod", online=True)
        sent = _fake_satellites(app)

        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "df -h", "target": "srv-prod"}})
        body = r.json()
        assert r.status_code == 200 and body["ok"] is True, body
        assert [d for d, _ in sent] == ["dev-b"]
        assert "target" not in sent[0][1]["args"]  # the satellite never sees `target`
        assert body["result"]["executed_on"]["alias"] == "srv-prod"

        r = await _dispatch(port, {"tool": "terminal", "target": "laptop", "args": {"command": "ls"}})
        assert r.json()["result"]["executed_on"]["alias"] == "laptop"
        assert sent[-1][0] == "dev-a"
    finally:
        server.should_exit = True


async def test_dispatch_ambiguous_without_target_and_never_calls_a_satellite(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        _pair(app, uid, "dev-a", "Laptop", online=True)
        _pair(app, uid, "dev-b", "Srv Prod", online=True)
        sent = _fake_satellites(app)
        r = await _dispatch(port, {"tool": "filesystem", "args": {"action": "list", "path": "/"}})
        err = r.json()["error"]
        assert r.status_code == 409 and err["code"] == "ambiguous_target"
        assert {d["alias"] for d in err["devices"]} == {"laptop", "srv-prod"}
        assert sent == []

        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "x", "target": "ghost"}})
        assert r.status_code == 404 and r.json()["error"]["code"] == "target_not_found"
    finally:
        server.should_exit = True


async def test_target_server_is_only_for_terminal(tmp_path: Path):
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        _pair(app, uid, "dev-a", "Laptop", online=True)
        r = await _dispatch(port, {"tool": "filesystem", "args": {"action": "list", "path": "/", "target": "server"}})
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_target"
        # `server` without a sandbox enabled by the plan: error, never falls back to the satellite
        r = await _dispatch(port, {"tool": "terminal", "args": {"command": "id", "target": "server"}})
        assert r.status_code == 403
    finally:
        server.should_exit = True


async def test_hello_persists_metadata_but_not_user_fields(tmp_path: Path):
    app, server, _ = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        _pair(app, uid, "dev-a", "Laptop", online=True)
        platform = app.state.platform
        platform.store.update_device_profile(uid, "dev-a", alias="meu-note", tags=["Pessoal"])
        sent: list[str] = []

        async def _send(ws, frame):
            sent.append(frame)

        platform.relay_hub._send = _send  # type: ignore[method-assign]
        hello = {
            "protocol_version": 1, "type": "hello", "os": "macos", "hostname": "nino-mbp",
            "capabilities": ["terminal", "filesystem"], "allowed_roots": ["/Users/nino/work"],
        }
        await platform.relay_hub.handle_incoming("dev-a", json.dumps(hello), SimpleNamespace())
        (d,) = platform.relay_hub.describe_devices(uid)
        assert (d["os"], d["hostname"]) == ("macos", "nino-mbp")
        assert d["tools"] == ["terminal", "filesystem"] and d["allowed_roots"] == ["/Users/nino/work"]
        assert d["alias"] == "meu-note" and d["tags"] == ["pessoal"]  # hello does not overwrite
    finally:
        server.should_exit = True


async def test_sensors_announced_in_hello_and_updated_by_frame(tmp_path: Path):
    app, server, _ = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        _pair(app, uid, "dev-a", "Laptop", online=True)
        hub = app.state.platform.relay_hub

        async def _send(ws, frame):
            pass

        hub._send = _send  # type: ignore[method-assign]
        many = [{"name": f"s{i}", "kind": "sys", "metric": "cpu_pct"} for i in range(40)]
        bad = [{"name": "Bad Name"}, {"name": "x" * 80}, "str", {"name": "ok", "kind": "k" * 99, "metric": "m", "target": "/x"}]
        hello = {"protocol_version": 1, "type": "hello", "sensors": bad + many}
        await hub.handle_incoming("dev-a", json.dumps(hello), SimpleNamespace())
        (d,) = hub.describe_devices(uid)
        assert len(d["sensors"]) == 32 and d["sensors"][0] == {"name": "ok", "kind": "k" * 20, "metric": "m"}
        frame = {"protocol_version": 1, "type": "sensors", "sensors": [{"name": "disco", "kind": "sys", "metric": "disk_pct"}]}
        await hub.handle_incoming("dev-a", json.dumps(frame), SimpleNamespace())
        (d,) = hub.describe_devices(uid)
        assert d["sensors"] == [{"name": "disco", "kind": "sys", "metric": "disk_pct"}]
        # old satellite: hello without "sensors" clears the list
        await hub.handle_incoming("dev-a", json.dumps({"protocol_version": 1, "type": "hello"}), SimpleNamespace())
        (d,) = hub.describe_devices(uid)
        assert d["sensors"] == []
    finally:
        server.should_exit = True


async def test_device_info_updates_folders_without_a_new_handshake(tmp_path: Path):
    app, server, _ = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        _pair(app, uid, "dev-a", "Laptop", online=True)
        hub = app.state.platform.relay_hub
        sent: list = []

        async def _send(ws, frame):
            sent.append(frame)

        hub._send = _send  # type: ignore[method-assign]
        frame = {"protocol_version": 1, "type": "device_info", "allowed_roots": ["/Users/me"], "mode": {"unattended": True}}
        await hub.handle_incoming("dev-a", json.dumps(frame), SimpleNamespace())
        (d,) = hub.describe_devices(uid)
        assert d["allowed_roots"] == ["/Users/me"] and d["unattended"] is True
        assert sent == []  # no hello_ack and no queued operations
    finally:
        server.should_exit = True


async def test_profile_rules_alias_unique_default_exclusive(tmp_path: Path):
    app, server, _ = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        store = app.state.platform.store
        _pair(app, uid, "dev-a", "Laptop", online=False)
        _pair(app, uid, "dev-b", "Laptop", online=False)
        assert {d["alias"] for d in app.state.platform.relay_hub.describe_devices(uid)} == {"laptop", "laptop-2"}
        assert store.update_device_profile(uid, "dev-b", alias="laptop") == "alias_taken"
        assert store.update_device_profile(uid, "dev-b", alias="Server") == "alias_reserved"
        assert store.update_device_profile(uid, "nope", alias="x") == "not_found"
        store.update_device_profile(uid, "dev-a", is_default=True)
        store.update_device_profile(uid, "dev-b", is_default=True)
        defaults = [d["alias"] for d in app.state.platform.relay_hub.describe_devices(uid) if d["default"]]
        assert defaults == ["laptop-2"]
    finally:
        server.should_exit = True


async def test_parked_ops_are_delivered_only_to_their_device(tmp_path: Path):
    app, server, _ = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        platform = app.state.platform
        _pair(app, uid, "dev-a", "Laptop", online=False)
        _pair(app, uid, "dev-b", "NAS", online=False)
        for op, dev in (("op-a", "dev-a"), ("op-b", "dev-b"), ("op-any", "")):
            platform.store.insert_pending_op(
                op, uid, dev, json.dumps({"call_id": op}), "terminal", False, _now_iso()
            )
        got = platform.relay_hub.dequeue_for_user("dev-b", uid)
        assert {o["op_id"] for o in got} == {"op-b", "op-any"}
        assert [o["op_id"] for o in platform.relay_hub.dequeue_for_user("dev-a", uid)] == ["op-a"]
    finally:
        server.should_exit = True


async def test_hello_modes_and_net_check_is_read_only_everywhere(tmp_path: Path):
    from nexus_platform_server.relay import TOOL_MUTABILITY, tool_mutable

    assert TOOL_MUTABILITY["net_check"] is False and tool_mutable("net_check", {}) is False
    assert TOOL_MUTABILITY["sys_check"] is False and tool_mutable("sys_check", {"action": "top"}) is False
    from nexus_platform_server.capabilities import SATELLITE_ONLY_TOOLS

    assert {"net_check", "sys_check"} <= SATELLITE_ONLY_TOOLS
    app, server, port = await _serve(tmp_path)
    try:
        uid = _user(app, None)
        _pair(app, uid, "dev-a", "Monitor", online=True)
        sent = _fake_satellites(app)
        hub = app.state.platform.relay_hub

        async def _noop(ws, frame):
            return None

        real_send = hub._send
        hub._send = _noop  # type: ignore[method-assign]
        hello = {"protocol_version": 1, "type": "hello", "os": "linux",
                 "mode": {"read_only": True, "unattended": True}}
        await hub.handle_incoming("dev-a", json.dumps(hello), SimpleNamespace())
        hub._send = real_send  # type: ignore[method-assign]
        (d,) = hub.describe_devices(uid)
        assert d["read_only"] is True and d["unattended"] is True

        r = await _dispatch(port, {"tool": "net_check", "args": {"action": "tcp", "host": "x", "port": 22}})
        assert r.status_code == 200 and sent[-1][1]["mutable"] is False
        assert r.json()["result"]["executed_on"]["alias"] == "monitor"
        r = await _dispatch(port, {"tool": "sys_check", "args": {"action": "all"}})
        assert r.status_code == 200 and sent[-1][1]["mutable"] is False
    finally:
        server.should_exit = True
