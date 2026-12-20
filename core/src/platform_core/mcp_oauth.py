# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""OAuth for hosted MCP servers (browser authorization-code + PKCE flow).

The MCP SDK's ``OAuthClientProvider`` is an ``httpx.Auth`` that drives the
whole flow *inside* a connection attempt: on a 401 it discovers metadata,
registers a client, calls ``redirect_handler(url)`` and then blocks in
``callback_handler()`` until the browser comes back with a code. We split that
across two HTTP requests with an asyncio future keyed by the ``state``:

1. ``start_flow`` launches a background task that connects with an
   *interactive* provider. Its redirect handler publishes the authorization
   URL (returned to the UI); its callback handler awaits ``flow.code``.
2. ``complete_flow`` (the ``/oauth/callback`` route) resolves that future; the
   background task finishes the token exchange, the provider persists tokens
   through :class:`SecretsTokenStorage`, and the connection closes.

Regular connections use a *non-interactive* provider: it can use/refresh
stored tokens but raises :class:`McpNeedsAuth` instead of opening a browser.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlparse

from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from . import secrets

log = logging.getLogger(__name__)

FLOW_TIMEOUT = 300.0
# Only used to build client metadata for a non-interactive provider when no
# client was registered yet; that path never reaches registration (see
# NexusMcpClient), so the value is never sent anywhere.
_PLACEHOLDER_REDIRECT = "http://127.0.0.1/api/mcp/oauth/callback"


class McpNeedsAuth(Exception):
    """The server requires (re)authorization through the browser flow."""


def secret_key(name: str) -> str:
    return f"mcp:{name}"


class SecretsTokenStorage:
    """``mcp.client.auth.TokenStorage`` backed by the secrets file.

    One JSON blob per server under ``mcp:<name>`` (``kind="mcp-oauth"``):
    ``{"tokens": {...}, "saved_at": <epoch>, "client_info": {...}}``. The
    generic ``OAuthBundle`` has no room for client registration or scope, so
    it is not used here.
    """

    def __init__(self, name: str) -> None:
        self._key = secret_key(name)

    def _load(self) -> dict[str, Any]:
        raw = secrets.get(self._key)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict[str, Any]) -> None:
        secrets.set(self._key, json.dumps(data), kind="mcp-oauth")

    async def get_tokens(self) -> OAuthToken | None:
        data = self._load()
        raw = data.get("tokens")
        if not raw:
            return None
        tok = OAuthToken.model_validate(raw)
        if tok.expires_in is not None:
            # The provider restarts the expiry clock from "now" on load.
            elapsed = int(time.time() - float(data.get("saved_at") or time.time()))
            tok = tok.model_copy(update={"expires_in": max(0, tok.expires_in - elapsed)})
        return tok

    async def set_tokens(self, tokens: OAuthToken) -> None:
        data = self._load()
        data["tokens"] = tokens.model_dump(mode="json", exclude_none=True)
        data["saved_at"] = time.time()
        self._save(data)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        raw = self._load().get("client_info")
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        data = self._load()
        data["client_info"] = client_info.model_dump(mode="json", exclude_none=True)
        self._save(data)


def has_tokens(name: str) -> bool:
    return bool(SecretsTokenStorage(name)._load().get("tokens"))


def clear(name: str) -> None:
    secrets.delete(secret_key(name))


def _stored_redirect_uri(name: str) -> str | None:
    info = SecretsTokenStorage(name)._load().get("client_info") or {}
    uris = info.get("redirect_uris") or []
    return str(uris[0]) if uris else None


@dataclass
class OAuthFlow:
    name: str
    url: asyncio.Future[str] = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    code: asyncio.Future[tuple[str, str | None]] = field(
        default_factory=lambda: asyncio.get_running_loop().create_future()
    )
    task: asyncio.Task[None] | None = None
    state: str | None = None


# state -> flow awaiting the browser callback; name -> its latest flow.
_BY_STATE: dict[str, OAuthFlow] = {}
_BY_NAME: dict[str, OAuthFlow] = {}


def make_provider(
    name: str,
    url: str,
    *,
    redirect_uri: str | None = None,
    flow: OAuthFlow | None = None,
) -> OAuthClientProvider:
    """Build the httpx auth for ``url``. ``flow=None`` -> non-interactive."""
    redirect_uri = redirect_uri or _stored_redirect_uri(name) or _PLACEHOLDER_REDIRECT
    meta = OAuthClientMetadata(
        client_name="Nexus",
        redirect_uris=[redirect_uri],  # type: ignore[list-item]
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
    )

    async def _noninteractive_redirect(_url: str) -> None:
        raise McpNeedsAuth(f"MCP server {name!r} requires authorization")

    async def _unreachable_callback() -> tuple[str, str | None]:  # pragma: no cover
        raise McpNeedsAuth(f"MCP server {name!r} requires authorization")

    if flow is None:
        return OAuthClientProvider(
            url, meta, SecretsTokenStorage(name), _noninteractive_redirect, _unreachable_callback
        )

    async def _redirect(auth_url: str) -> None:
        state = (parse_qs(urlparse(auth_url).query).get("state") or [""])[0]
        flow.state = state
        _BY_STATE[state] = flow
        if not flow.url.done():
            flow.url.set_result(auth_url)

    async def _callback() -> tuple[str, str | None]:
        return await asyncio.wait_for(flow.code, FLOW_TIMEOUT)

    return OAuthClientProvider(
        url, meta, SecretsTokenStorage(name), _redirect, _callback, timeout=FLOW_TIMEOUT
    )


def _drop(flow: OAuthFlow) -> None:
    if flow.state:
        _BY_STATE.pop(flow.state, None)
    if _BY_NAME.get(flow.name) is flow:
        _BY_NAME.pop(flow.name, None)


async def start_flow(name: str, config: Any, redirect_uri: str) -> dict[str, Any]:
    """Begin authorizing ``name``. Returns ``{"authorization_url": ...}`` or,
    when stored tokens are still valid, ``{"authorized": True}``."""
    from .mcp_lifecycle import NexusMcpClient

    old = _BY_NAME.get(name)
    if old is not None and old.task is not None and not old.task.done():
        old.task.cancel()
        _drop(old)

    flow = OAuthFlow(name=name)
    _BY_NAME[name] = flow
    provider = make_provider(name, config.url, redirect_uri=redirect_uri, flow=flow)

    async def _run() -> None:
        try:
            async with NexusMcpClient(config, auth=provider) as client:
                await client.list_tools()
        except BaseException as e:
            if not flow.url.done():
                # A BaseException (BaseExceptionGroup/CancelledError) must never be
                # stored on the future as-is: convert it to a readable Exception.
                flow.url.set_exception(e if isinstance(e, Exception) else RuntimeError(_describe(e)))
            raise
        finally:
            _drop(flow)

    flow.task = asyncio.create_task(_run())
    flow.task.add_done_callback(lambda t: t.cancelled() or t.exception())  # mark retrieved

    waiter = asyncio.ensure_future(asyncio.shield(flow.url))
    done, _ = await asyncio.wait({waiter, flow.task}, return_when=asyncio.FIRST_COMPLETED, timeout=60)
    if flow.url.done() and not flow.url.cancelled() and flow.url.exception() is None:
        return {"authorization_url": flow.url.result()}
    if flow.task in done and not flow.task.cancelled() and flow.task.exception() is None:
        return {"authorized": True}  # existing tokens were still good
    # Failed or timed out: capture the cause, then consume every pending future
    # silently (gather with return_exceptions) so neither a BaseException nor a
    # "never retrieved" warning can escape — callers always get a RuntimeError.
    err = flow.url.exception() if flow.url.done() and not flow.url.cancelled() else None
    waiter.cancel()
    flow.task.cancel()
    _drop(flow)
    await asyncio.gather(waiter, flow.task, return_exceptions=True)
    if flow.url.done() and not flow.url.cancelled():
        flow.url.exception()  # mark retrieved
    if err is None and flow.task.done() and not flow.task.cancelled():
        err = flow.task.exception()
    msg = _describe(err) if err else "timed out waiting for the authorization URL"
    raise RuntimeError(msg) from err


def _describe(e: BaseException) -> str:
    subs = getattr(e, "exceptions", None)  # ExceptionGroup from anyio task groups
    if subs:
        return "; ".join(_describe(x) for x in subs)
    return str(e) or type(e).__name__


async def complete_flow(state: str, code: str | None, error: str | None) -> str:
    """Resolve the pending flow for ``state``; returns the server name.

    Raises ``KeyError`` for an unknown/expired state and ``RuntimeError`` when
    the token exchange / connection fails.
    """
    flow = _BY_STATE.get(state)
    if flow is None or flow.task is None:
        raise KeyError(state)
    if error or not code:
        flow.code.set_exception(RuntimeError(error or "no authorization code"))
    else:
        flow.code.set_result((code, state))
    try:
        await asyncio.wait_for(asyncio.shield(flow.task), 60)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(_describe(e)) from e
    return flow.name
