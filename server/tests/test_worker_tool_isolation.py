# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Conformance — invariante nº 1: o worker do servidor não executa nada de máquina.

O registry do worker é o do ``platform_core`` (mesmo build do app) passado por
``strip_machine_tools`` antes de servir turnos: toda tool de ``LOCAL_TOOLS``
(chrome/CDP, terminal, delegate…) sai. Com ``bridge_tools`` ligado, a tool
pedida volta como **proxy stub** — spec original, execução no satélite.

O E2E que spawna o worker de verdade (``test_smoke_two_users``) já afirma o
caminho "bridge desligado"; aqui a mesma invariante é fixada sem rede, nos
dois caminhos, junto do contrato do stub (nunca executa local).

A enumeração usa ``list_handlers()``, **não** ``specs()``: a descoberta
progressiva filtra ``specs()`` para o core do turno, e foi exatamente por isso
que as tools escondidas (``browser``/``page``/``site_credentials``) escapavam
do strip original.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nexus_platform_worker import bridge as bridge_mod
from nexus_platform_worker.local_tools import LOCAL_TOOLS, strip_machine_tools
from platform_core.agent._loom_bridge.registry import AgentHandlers, build_tool_registry
from platform_core.skills.registry import SkillRegistry

# Só entram no build quando algo está configurado (delegate agents / ACP
# gateway). As demais são incondicionais e servem de prova de que a lista não
# é fictícia.
_CONDITIONAL = {"agent_delegate", "delegate_status", "acp_call"}

# Tools de servidor que o strip NUNCA toca.
_SERVER_TOOLS = {"ask_user", "history_recall", "vault_read", "http_call", "skills_list"}


def _registry(tmp_path: Path):
    return build_tool_registry(
        skill_registry=SkillRegistry(tmp_path / "skills"),
        handlers=AgentHandlers(),
    )


def _names(registry) -> set[str]:
    """Handlers registrados — inclui os escondidos pela descoberta."""
    return set(registry.list_handlers())


def _spec(registry, name: str):
    return next(spec for spec in registry.specs() if spec.name == name)


def test_local_tools_are_real_registered_tools(tmp_path: Path) -> None:
    """A lista de 'tools de máquina' aponta para tools que o build registra."""
    names = _names(_registry(tmp_path))
    unconditional = LOCAL_TOOLS - _CONDITIONAL
    assert unconditional <= names, f"lista desatualizada: {unconditional - names}"


def test_all_machine_tools_are_registered_here(tmp_path: Path) -> None:
    """No build padrão, 4 das 7 são incondicionais — o strip tem o que provar."""
    names = _names(_registry(tmp_path))
    assert {"terminal", "browser", "page", "site_credentials"} <= names


def test_bridge_off_leaves_no_machine_tool(tmp_path: Path) -> None:
    registry = _registry(tmp_path)
    before = _names(registry)
    removed, bridged = strip_machine_tools(
        registry, bridge_tools=set(), gateway_url="http://gw", instance_token="tok"
    )

    after = _names(registry)
    assert not (LOCAL_TOOLS & after), f"tool de máquina sobreviveu ao strip: {LOCAL_TOOLS & after}"
    assert bridged == []
    assert set(removed) == LOCAL_TOOLS & before
    # Tools de servidor continuam: o strip não é um registry vazio.
    assert _SERVER_TOOLS <= after


def test_hidden_tools_are_stripped_too(tmp_path: Path) -> None:
    """`specs()` é filtrado pela descoberta; o strip não pode depender dele."""
    registry = _registry(tmp_path)
    # browser/page/site_credentials existem como handler mas NÃO no schema.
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
    # Não pedida ⇒ nem stub: nada de execução local, nada de tool fantasma.
    assert "browser" not in names
    # O LLM vê a tool normal — a spec é a original, não uma inventada.
    stubbed = _spec(registry, "terminal")
    # só ganha o parâmetro opcional `target` (multi-satélite); o resto é a spec original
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
    """O stub despacha ao gateway; nada roda no processo do worker."""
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
    """Se o registry não deixar remover, o worker NÃO pode subir servindo turnos."""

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
