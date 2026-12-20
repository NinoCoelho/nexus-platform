# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""MCP config CRUD, secret handling, mcpServers import and the OAuth plumbing."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from platform_core import config_file, mcp_oauth, secrets
from platform_core.mcp_config_ops import MASK
from platform_core.server.routes.mcp import router


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config_file, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(secrets, "SECRETS_PATH", tmp_path / "secrets.toml")
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


REMOTE = {
    "transport": "streamable-http",
    "url": "https://example.com/mcp",
    "headers": {"Authorization": "Bearer abc123", "X-Team": "red"},
}


def test_put_extracts_secrets_and_masks_on_get(env):
    r = env.put("/mcp/config/gh", json=REMOTE)
    assert r.status_code == 200, r.text
    assert r.json()["reloaded"] is False  # no agent in this app; the save still happened
    stored = config_file.load().mcp.servers["gh"]
    assert stored.headers["Authorization"] == "$MCP_GH_AUTHORIZATION"
    assert stored.headers["X-Team"] == "red"
    assert secrets.get("MCP_GH_AUTHORIZATION") == "Bearer abc123"
    shown = env.get("/mcp/config").json()["servers"]["gh"]
    assert shown["headers"]["Authorization"] == "$MCP_GH_AUTHORIZATION"  # a ref, not a secret


def test_masked_placeholder_keeps_existing_value(env):
    env.put("/mcp/config/gh", json=REMOTE)
    body = {**REMOTE, "headers": {"Authorization": MASK}, "env": {}}
    assert env.put("/mcp/config/gh", json=body).status_code == 200
    assert secrets.get("MCP_GH_AUTHORIZATION") == "Bearer abc123"
    # a mask with nothing behind it is rejected instead of stored literally
    bad = {**REMOTE, "headers": {"X-Api-Key": MASK}}
    assert env.put("/mcp/config/other", json=bad).status_code == 422


def test_plain_sensitive_values_are_masked_when_found_in_config(env):
    cfg = config_file.load()
    from platform_core.config_schema import McpServerEntry

    cfg.mcp.servers["raw"] = McpServerEntry(transport="stdio", command=["x"], env={"API_KEY": "plain", "MODE": "a"})
    config_file.save(cfg)
    shown = env.get("/mcp/config").json()["servers"]["raw"]
    assert shown["env"] == {"API_KEY": MASK, "MODE": "a"}


def test_validation(env):
    assert env.put("/mcp/config/bad name", json=REMOTE).status_code == 422
    assert env.put("/mcp/config/a__b", json=REMOTE).status_code == 422
    assert env.put("/mcp/config/x", json={"transport": "stdio"}).status_code == 422
    assert env.put("/mcp/config/x", json={"transport": "sse"}).status_code == 422
    assert env.put("/mcp/config/x", json={"transport": "carrier-pigeon"}).status_code == 422
    assert env.put("/mcp/config/x", json={"transport": "stdio", "command": ["a"], "auth": "oauth"}).status_code == 422


def test_enable_toggle_and_delete_cleans_secrets_and_tokens(env):
    body = {**REMOTE, "auth": "oauth"}
    env.put("/mcp/config/gh", json=body)
    secrets.set(mcp_oauth.secret_key("gh"), "{}", kind="mcp-oauth")

    r = env.patch("/mcp/config/gh/enabled", json={"enabled": False})
    assert r.status_code == 200 and config_file.load().mcp.servers["gh"].enabled is False
    assert config_file.load().mcp.servers["gh"].auth == "oauth"  # survives the save round-trip
    assert env.patch("/mcp/config/nope/enabled", json={"enabled": True}).status_code == 404
    assert env.patch("/mcp/config/gh/enabled", json={"enabled": "yes"}).status_code == 422

    assert env.delete("/mcp/config/gh").status_code == 200
    assert "gh" not in config_file.load().mcp.servers
    assert secrets.get("MCP_GH_AUTHORIZATION") is None
    assert secrets.get("mcp:gh") is None
    assert env.delete("/mcp/config/gh").status_code == 404


def test_import_converts_claude_desktop_shape_without_saving(env):
    payload = {
        "mcpServers": {
            "fs": {"command": "npx", "args": ["-y", "@x/fs", "/tmp"], "env": {"TOKEN": "t"}},
            "my.remote": {"url": "https://h/mcp", "type": "http", "headers": {"Authorization": "Bearer z"}},
            "legacy": {"url": "https://h/sse", "type": "sse", "disabled": True},
            "broken": {"args": ["x"]},
        }
    }
    r = env.post("/mcp/import", json=payload)
    assert r.status_code == 200, r.text
    rows = {x["name"]: x for x in r.json()["servers"]}
    assert rows["fs"]["entry"]["command"] == ["npx", "-y", "@x/fs", "/tmp"]
    assert rows["fs"]["entry"]["transport"] == "stdio"
    assert rows["my-remote"]["entry"]["transport"] == "streamable-http"
    assert rows["my-remote"]["entry"]["headers"] == {"Authorization": "Bearer z"}
    assert rows["legacy"]["entry"]["transport"] == "sse" and rows["legacy"]["entry"]["enabled"] is False
    assert rows["broken"]["error"]
    assert config_file.load().mcp.servers == {}  # preview only
    assert env.post("/mcp/import", json={"nope": 1}).status_code == 422


async def test_token_storage_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "SECRETS_PATH", tmp_path / "secrets.toml")
    st = mcp_oauth.SecretsTokenStorage("gh")
    assert await st.get_tokens() is None and not mcp_oauth.has_tokens("gh")
    await st.set_tokens(OAuthToken(access_token="a", refresh_token="r", expires_in=3600))
    await st.set_client_info(
        OAuthClientInformationFull(client_id="cid", redirect_uris=["http://h/api/mcp/oauth/callback"])
    )
    tok = await mcp_oauth.SecretsTokenStorage("gh").get_tokens()
    assert tok and tok.access_token == "a" and tok.refresh_token == "r" and 3590 <= tok.expires_in <= 3600
    info = await st.get_client_info()
    assert info and info.client_id == "cid"
    assert mcp_oauth.has_tokens("gh")
    # tokens + client info share one secret, flagged with its own kind
    assert secrets.list_all()[0]["kind"] == "mcp-oauth"
    mcp_oauth.clear("gh")
    assert not mcp_oauth.has_tokens("gh")


async def test_oauth_start_then_callback(tmp_path, monkeypatch):
    """The start/callback split: the provider's redirect handler publishes the URL,
    its callback handler blocks until complete_flow() delivers the code."""
    monkeypatch.setattr(secrets, "SECRETS_PATH", tmp_path / "secrets.toml")
    from platform_core import mcp_lifecycle

    class FakeClient:
        def __init__(self, config, auth=None):
            self.auth = auth

        async def __aenter__(self):
            ctx = self.auth.context
            await ctx.redirect_handler("https://auth.example/authorize?client_id=c&state=ST1")
            code, state = await ctx.callback_handler()
            assert (code, state) == ("the-code", "ST1")
            await ctx.storage.set_tokens(OAuthToken(access_token="tok"))
            return self

        async def __aexit__(self, *a):
            return None

        async def list_tools(self):
            return []

    monkeypatch.setattr(mcp_lifecycle, "NexusMcpClient", FakeClient)
    cfg = SimpleNamespace(url="https://example.com/mcp")
    res = await mcp_oauth.start_flow("gh", cfg, "http://gw/api/mcp/oauth/callback")
    assert res == {"authorization_url": "https://auth.example/authorize?client_id=c&state=ST1"}
    with pytest.raises(KeyError):
        await mcp_oauth.complete_flow("other-state", "x", None)
    assert await mcp_oauth.complete_flow("ST1", "the-code", None) == "gh"
    assert mcp_oauth.has_tokens("gh")
    assert not mcp_oauth._BY_STATE and not mcp_oauth._BY_NAME  # flow cleaned up


def _exploding_client(boom: BaseException):
    class ExplodingClient:
        def __init__(self, config, auth=None):
            pass

        async def __aenter__(self):
            raise boom

        async def __aexit__(self, *a):
            return None

    return ExplodingClient


async def test_start_flow_converts_sdk_base_exceptions_to_readable_errors(tmp_path, monkeypatch):
    """A BaseExceptionGroup (anyio task groups) or CancelledError escaping the SDK
    must surface as a readable RuntimeError — never as a raw BaseException."""
    from mcp.client.auth import OAuthRegistrationError

    from platform_core import mcp_lifecycle

    monkeypatch.setattr(secrets, "SECRETS_PATH", tmp_path / "secrets.toml")
    cfg = SimpleNamespace(url="https://example.com/mcp")
    cases = [
        (BaseExceptionGroup("oauth", [OAuthRegistrationError("Registration failed: 404")]), "Registration failed: 404"),
        (asyncio.CancelledError(), "CancelledError"),
    ]
    for boom, expected in cases:
        monkeypatch.setattr(mcp_lifecycle, "NexusMcpClient", _exploding_client(boom))
        with pytest.raises(RuntimeError) as ei:
            await mcp_oauth.start_flow("gh", cfg, "http://gw/api/mcp/oauth/callback")
        assert expected in str(ei.value)
        assert not mcp_oauth._BY_STATE and not mcp_oauth._BY_NAME  # flow cleaned up


def test_oauth_start_route_answers_502_with_the_real_cause(env, monkeypatch):
    """The Authorize button must get a readable 502 (detail carries the SDK
    cause), never an opaque 500 from a leaked BaseExceptionGroup."""
    from mcp.client.auth import OAuthRegistrationError

    from platform_core import mcp_lifecycle

    boom = BaseExceptionGroup("oauth", [OAuthRegistrationError("Registration failed: 404")])
    monkeypatch.setattr(mcp_lifecycle, "NexusMcpClient", _exploding_client(boom))
    env.put("/mcp/config/gh", json={**REMOTE, "auth": "oauth"})
    r = env.post("/mcp/oauth/gh/start", json={"redirect_base": "http://gw"})
    assert r.status_code == 502, r.text
    assert "Registration failed: 404" in r.json()["detail"]


def test_recommended_github_is_pat_header_not_oauth():
    from platform_core.workflows.connectors import RECOMMENDED_MCP

    gh = next(r for r in RECOMMENDED_MCP if r["id"] == "github")
    # hosted GitHub MCP has no dynamic client registration: fine-grained PAT by header
    assert gh["auth"] == "header"
    assert "PAT" in gh["description"]


async def test_noninteractive_provider_never_opens_a_browser(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "SECRETS_PATH", tmp_path / "secrets.toml")
    p = mcp_oauth.make_provider("gh", "https://example.com/mcp")
    with pytest.raises(mcp_oauth.McpNeedsAuth):
        await p.context.redirect_handler("https://auth.example/authorize")


async def test_client_without_tokens_reports_needs_auth(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "SECRETS_PATH", tmp_path / "secrets.toml")
    from platform_core.mcp_lifecycle import NexusMcpClient, NexusMcpServerConfig, test_mcp_connection

    cfg = NexusMcpServerConfig(name="gh", transport="streamable-http", url="https://example.com/mcp", auth="oauth")
    with pytest.raises(mcp_oauth.McpNeedsAuth):
        await NexusMcpClient(cfg).__aenter__()
    res = await test_mcp_connection({"name": "gh", "transport": "streamable-http", "url": "https://x/mcp", "auth": "oauth"})
    assert res["ok"] is False and res["needs_auth"] is True


async def test_hot_reload_with_no_servers_clears_manager(env):
    from platform_core.server.routes.mcp import hot_reload

    unregistered: list[str] = []
    old = SimpleNamespace(_cached_handlers=[SimpleNamespace(tool=SimpleNamespace(name="t__x"))])

    async def _aexit(*a):
        return None

    old.__aexit__ = _aexit
    reg = SimpleNamespace(unregister=unregistered.append)
    state = SimpleNamespace(agent=SimpleNamespace(_loom=SimpleNamespace(_tools=reg)), mcp_manager=old)
    req = SimpleNamespace(app=SimpleNamespace(state=state))
    out = await hot_reload(req)  # type: ignore[arg-type]
    assert out["servers"] == [] and state.mcp_manager is None and unregistered == ["t__x"]
