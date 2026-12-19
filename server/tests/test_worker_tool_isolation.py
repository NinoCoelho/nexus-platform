# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Conformance — invariant #1: the server worker executes nothing machine-level.

The worker registry is the ``platform_core`` one (same build as the app) passed through
``strip_machine_tools`` before serving turns: every ``LOCAL_TOOLS`` tool
(chrome/CDP, terminal, delegate…) is removed. With ``bridge_tools`` on, the requested
tool comes back as a **proxy stub** — original spec, execution on the satellite.

The E2E that really spawns the worker (``test_smoke_two_users``) already asserts the
"bridge off" path; here the same invariant is pinned without a network, on
both paths, along with the stub contract (never executes locally).

The enumeration uses ``list_handlers()``, **not** ``specs()``: progressive
discovery filters ``specs()`` down to the turn's core, and that is exactly why
the hidden tools (``browser``/``page``/``site_credentials``) escaped
the original strip.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nexus_platform_worker import bridge as bridge_mod
from nexus_platform_worker.local_tools import LOCAL_TOOLS, strip_machine_tools
from platform_core.agent._loom_bridge.registry import AgentHandlers, build_tool_registry
from platform_core.skills.registry import SkillRegistry

# Only enter the build when something is configured (delegate agents / ACP
# gateway). The others are unconditional and serve as proof that the list is not
# fictitious.
_CONDITIONAL = {"agent_delegate", "delegate_status", "acp_call"}

# Server tools that the strip NEVER touches.
_SERVER_TOOLS = {"ask_user", "history_recall", "vault_read", "http_call", "skills_list"}


def _registry(tmp_path: Path):
    return build_tool_registry(
        skill_registry=SkillRegistry(tmp_path / "skills"),
        handlers=AgentHandlers(),
    )


def _names(registry) -> set[str]:
    """Registered handlers — includes the ones hidden by discovery."""
    return set(registry.list_handlers())


def _spec(registry, name: str):
    return next(spec for spec in registry.specs() if spec.name == name)


def test_local_tools_are_real_registered_tools(tmp_path: Path) -> None:
    """The 'machine tools' list points to tools that the build registers."""
    names = _names(_registry(tmp_path))
    unconditional = LOCAL_TOOLS - _CONDITIONAL
    assert unconditional <= names, f"outdated list: {unconditional - names}"


def test_all_machine_tools_are_registered_here(tmp_path: Path) -> None:
    """In the default build, 4 of the 7 are unconditional — the strip has something to prove."""
    names = _names(_registry(tmp_path))
    assert {"terminal", "browser", "page", "site_credentials"} <= names


def test_bridge_off_leaves_no_machine_tool(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    before = _names(registry)
    removed, bridged = strip_machine_tools(
        registry, bridge_tools=set(), gateway_url="http://gw", instance_token="tok"
    )

    after = _names(registry)
    assert not (LOCAL_TOOLS & after), f"machine tool survived the strip: {LOCAL_TOOLS & after}"
    assert bridged == []
    assert set(removed) == LOCAL_TOOLS & before
    # Server tools remain: the strip is not an empty registry.
    assert _SERVER_TOOLS <= after


def test_hidden_tools_are_stripped_too(tmp_path: Path) -> None:
    """`specs()` is filtered by discovery; the strip must not depend on it."""
    registry = _registry(tmp_path)
    # browser/page/site_credentials exist as handlers but NOT in the schema.
    assert {"browser", "page", "site_credentials"} <= _names(registry)
    assert not ({"browser", "page", "site_credentials"} & {s.name for s in registry.specs()})

    removed, _ = strip_machine_tools(
        registry, bridge_tools=set(), gateway_url="", instance_token="tok"
    )
    assert {"browser", "page", "site_credentials"} <= set(removed)


def test_partial_bridge_keeps_only_the_requested_stub(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    original = _spec(registry, "terminal")

    removed, bridged = strip_machine_tools(
        registry,
        bridge_tools={"terminal"},
        gateway_url="http://gw",
        instance_token="tok",
    )

    names = _names(registry)
    assert bridged == ["terminal"]
    assert "terminal" in names
    assert "terminal" in removed
    # Not requested ⇒ not even a stub: no local execution, no phantom tool.
    assert "browser" not in names
    # The LLM sees the normal tool — the spec is the original, not an invented one.
    stubbed = _spec(registry, "terminal")
    # only gains the optional `target` parameter (multi-satellite); the rest is the original spec
    extra = dict(stubbed.parameters["properties"])
    assert extra.pop("target")["type"] == "string"
    assert {**stubbed.parameters, "properties": extra} == original.parameters
    assert stubbed.description == original.description


def test_bridge_without_gateway_url_never_registers_a_stub(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    strip_machine_tools(
        registry, bridge_tools={"terminal"}, gateway_url="", instance_token="tok"
    )
    assert "terminal" not in _names(registry)


async def test_bridge_stub_never_executes_locally(tmp_path: Path, monkeypatch) -> None:
    """The stub dispatches to the gateway; nothing runs in the worker process."""
    calls: list[dict] = []

    class _FakeResponse:
        status_code = 200
        text = '{"ok": true, "call_id": "c1", "result": {"stdout": "remote"}}'

        def json(self) -> dict:
            return json.loads(self.text)

    class _FakeClient:
        def __init__(self, **kwargs) -> None:
            self._kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc) -> bool:
            return False

        async def post(self, url, headers=None, json=None):  # noqa: A002 — assinatura do httpx
            calls.append({"url": url, "headers": headers, "json": json})
            return _FakeResponse()

    monkeypatch.setattr(bridge_mod.httpx, "AsyncClient", _FakeClient)

    registry = _registry(tmp_path)
    strip_machine_tools(
        registry,
        bridge_tools={"terminal"},
        gateway_url="http://gw.local",
        instance_token="instance-token",
    )

    result = await registry.dispatch("terminal", {"command": "touch /tmp/leak"})

    assert "remote" in result.text
    assert len(calls) == 1
    call = calls[0]
    assert call["url"] == "http://gw.local/internal/bridge/dispatch"
    assert call["headers"]["Authorization"] == "Bearer instance-token"
    assert call["json"]["tool"] == "terminal"
    assert call["json"]["args"] == {"command": "touch /tmp/leak"}


async def test_bridge_failure_is_a_tool_result_not_a_crash(tmp_path: Path, monkeypatch) -> None:
    class _BrokenClient:
        def __init__(self, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc) -> bool:
            return False

        async def post(self, *args, **kwargs):
            raise OSError("gateway fora")

    monkeypatch.setattr(bridge_mod.httpx, "AsyncClient", _BrokenClient)

    registry = _registry(tmp_path)
    strip_machine_tools(
        registry,
        bridge_tools={"terminal"},
        gateway_url="http://gw.local",
        instance_token="tok",
    )
    result = await registry.dispatch("terminal", {"command": "x"})

    payload = json.loads(result.text)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "bridge_unreachable"


def test_strip_is_fail_closed_when_removal_fails(tmp_path: Path) -> None:
    """If the registry doesn't allow removal, the worker MUST NOT come up serving turns."""

    class _StubbornRegistry:
        def __init__(self, inner) -> None:
            self._inner = inner
            self._handlers = inner._handlers

        def specs(self):
            return self._inner.specs()

        def unregister(self, name: str) -> None:
            pass  # finge remover

        def has(self, name: str) -> bool:
            return self._inner.has(name)

        def register(self, handler) -> None:
            self._inner.register(handler)

    inner = _registry(tmp_path)
    with pytest.raises(RuntimeError, match="invariant"):
        strip_machine_tools(
            _StubbornRegistry(inner),
            bridge_tools=set(),
            gateway_url="",
            instance_token="tok",
        )
