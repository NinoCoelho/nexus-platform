# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Anthropic-compatible third-party endpoints: the request that leaves the engine."""

from __future__ import annotations

import httpx2
import pytest

from platform_core.agent.llm.anthropic import AnthropicProvider
from platform_core.agent.llm.types import ChatMessage, Role
from platform_core.agent.registry import build_registry
from platform_core.config_schema import NexusConfig, ProviderConfig
from platform_core.providers.catalog import load_catalog

ZAI = "https://api.z.ai/api/anthropic"


async def _sent(provider: AnthropicProvider) -> httpx2.Request:
    """Runs one chat against a fake transport and returns the HTTP request sent."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "glm-5.3",
            "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
        })

    # Swap only the transport: ``with_options`` would rebuild the client and re-read the environment.
    provider._client._client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    reply = await provider.chat([ChatMessage(role=Role.USER, content="hi")], model="glm-5.3")
    assert reply.content == "ok"
    return seen[0]


@pytest.mark.parametrize("base_url", [ZAI, ZAI + "/", ZAI + "/v1"])
async def test_custom_endpoint_uses_bearer_only(monkeypatch, base_url: str) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-must-not-leak")
    req = await _sent(AnthropicProvider(api_key="zai-key", base_url=base_url))
    assert str(req.url) == ZAI + "/v1/messages"
    assert req.headers["authorization"] == "Bearer zai-key"
    assert "x-api-key" not in req.headers
    assert "oauth" not in req.headers.get("anthropic-beta", "")


@pytest.mark.parametrize("base_url", ["", "https://api.anthropic.com", "https://api.anthropic.com/v1"])
async def test_anthropic_itself_is_unchanged(monkeypatch, base_url: str) -> None:
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    req = await _sent(AnthropicProvider(api_key="sk-ant-x", base_url=base_url))
    assert str(req.url) == "https://api.anthropic.com/v1/messages"
    # Which header carries an API key is up to the SDK version.
    sent = (req.headers.get("x-api-key"), req.headers.get("authorization"))
    assert "sk-ant-x" in sent or "Bearer sk-ant-x" in sent


async def test_registry_passes_the_configured_base_url(monkeypatch) -> None:
    monkeypatch.setenv("ZAI_API_KEY", "zai-key")
    cfg = NexusConfig(
        providers={"zai": ProviderConfig(base_url=ZAI, api_key_env="ZAI_API_KEY", type="anthropic")},
        models=[],
    )
    req = await _sent(build_registry(cfg)._providers["zai"])
    assert req.url.host == "api.z.ai"
    assert req.headers["authorization"] == "Bearer zai-key"


def test_catalog_entry_lists_models_the_endpoint_serves() -> None:
    entry = next(e for e in load_catalog() if e.id == "zai-anthropic")
    assert entry.runtime_kind == "anthropic" and entry.base_url == ZAI
    assert all(m.id.startswith("glm-") for m in entry.default_models)
