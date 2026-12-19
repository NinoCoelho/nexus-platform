# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""A janela informada pelo gateway (NEXUS_LLM_CONTEXT_WINDOW) vale para QUALQUER
nome de modelo que o chat use — não só para o modelo de ambiente "auto".

Sem isto o anel de contexto mostrava 32K para "GLM+" (nome lógico do gateway)
e o loop do agente compactava cedo demais.
"""

from __future__ import annotations

import pytest

from platform_core.agent.loop.agent import Agent
from platform_core.server.services.context_usage import configured_context_window


@pytest.fixture(autouse=True)
def _no_inherited_env(monkeypatch):
    monkeypatch.delenv("NEXUS_LLM_CONTEXT_WINDOW", raising=False)
    monkeypatch.delenv("NEXUS_LLM_MODEL", raising=False)


@pytest.mark.parametrize("name", ["GLM+", "GLM-Flash", "strategy:performance", "auto", ""])
def test_gateway_names_use_the_hosts_window(monkeypatch, name):
    monkeypatch.setenv("NEXUS_LLM_CONTEXT_WINDOW", "200000")
    assert configured_context_window(name) == 200_000


def test_standalone_without_env_is_unchanged(monkeypatch):
    assert configured_context_window("") == 0  # sem env: o chamador aplica o fallback de 32K
    assert configured_context_window("modelo-desconhecido") == 0
    assert configured_context_window("glm-4.6") == 128_000  # tabela por nome continua valendo


def test_agent_loop_uses_the_same_window(monkeypatch):
    monkeypatch.setenv("NEXUS_LLM_CONTEXT_WINDOW", "200000")
    agent = object.__new__(Agent)
    agent._nexus_cfg = None
    assert agent._context_window_for("GLM+") == 200_000
    assert agent._context_window_for(None) == 200_000
    monkeypatch.delenv("NEXUS_LLM_CONTEXT_WINDOW")
    assert agent._context_window_for("GLM+") == 0


def test_effective_window_honors_host_for_every_gate(monkeypatch):
    """precheck, loom/compactor e sessions usam effective_context_window — eles
    liam 32K para "strategy:*" enquanto o medidor mostrava 200K."""
    from platform_core.agent.loop.overflow import DEFAULT_FALLBACK_WINDOW, effective_context_window

    monkeypatch.setenv("NEXUS_LLM_CONTEXT_WINDOW", "200000")
    assert effective_context_window("strategy:economy") == 200_000
    assert effective_context_window("GLM-Flash") == 200_000
    # um valor configurado no próprio modelo continua vencendo o do host
    assert effective_context_window("strategy:economy", 64_000) == 64_000
    monkeypatch.delenv("NEXUS_LLM_CONTEXT_WINDOW")
    assert effective_context_window("strategy:economy") == DEFAULT_FALLBACK_WINDOW


def test_turn_launcher_precheck_window_uses_host(monkeypatch):
    from platform_core.server.services.turn_launcher import _resolve_context_window

    monkeypatch.setenv("NEXUS_LLM_CONTEXT_WINDOW", "200000")
    assert _resolve_context_window("strategy:economy")[1] == 200_000
