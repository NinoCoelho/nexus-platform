# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""`net_check` / `sys_check` stubs: expected schema and idempotent registration (execution is always on the satellite)."""

from __future__ import annotations

from nexus_platform_worker.local_tools import register_net_check_tool, register_sys_check_tool


class _Registry:
    def __init__(self) -> None:
        self.handlers: dict[str, object] = {}

    def has(self, name: str) -> bool:
        return name in self.handlers

    def register(self, handler) -> None:  # noqa: ANN001
        self.handlers[handler._spec.name] = handler


def _spec(reg: _Registry, name: str):
    h = reg.handlers[name]
    return h._spec


def test_sys_check_stub_registers_once_with_target_and_actions():
    reg = _Registry()
    assert register_sys_check_tool(reg, gateway_url="http://gw", instance_token="t") is True
    assert register_sys_check_tool(reg, gateway_url="http://gw", instance_token="t") is False
    props = _spec(reg, "sys_check").parameters["properties"]
    assert set(props["action"]["enum"]) == {"uptime", "cpu", "memory", "disk", "top", "all"}
    assert "target" in props and {"path", "by", "limit"} <= set(props)


def test_sys_check_needs_a_gateway():
    assert register_sys_check_tool(_Registry(), gateway_url="", instance_token="t") is False


def test_net_check_stub_exposes_dns_and_targets():
    reg = _Registry()
    assert register_net_check_tool(reg, gateway_url="http://gw", instance_token="t") is True
    props = _spec(reg, "net_check").parameters["properties"]
    assert "dns" in props["action"]["enum"]
    assert props["targets"]["maxItems"] == 10 and "target" in props
