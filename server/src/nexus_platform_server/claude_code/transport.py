# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""httpx transport that makes Claude Code look like one more OpenAI-compatible upstream.

Mounted on the gateway's ``upstream_client`` for a reserved host, so routing, quota, retries,
metering and the model probe need no special case.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

import httpx

from .openai_adapter import (
    ChunkBuilder,
    ClaudeRequest,
    build_request,
    collect,
    with_breakpoint_ttl,
    without_breakpoint,
)
from .runner import ClaudeCodeError, ClaudeExecutor, LocalClaudeExecutor

_log = logging.getLogger(__name__)

KIND = "claude_code"
CLAUDE_CODE_HOST = "claude-code.invalid"  # RFC 2606: can never be a real server
CLAUDE_CODE_BASE_URL = f"http://{CLAUDE_CODE_HOST}/v1"
# CLI aliases: each one always means the latest model of its line.
MODELS = ("sonnet", "opus", "haiku", "fable")
_CONTEXT_WINDOW = 200_000


def is_reserved_url(url: str | None) -> bool:
    try:
        return (urlsplit(url or "").hostname or "").rstrip(".").lower() == CLAUDE_CODE_HOST
    except ValueError:
        return False


def _error(exc: ClaudeCodeError) -> httpx.Response:
    error = {"message": exc.message, "type": exc.code, "code": exc.code}
    return httpx.Response(exc.status, json={"error": error})


class _SSE(httpx.AsyncByteStream):
    def __init__(self, events: Any, first: dict[str, Any], req: ClaudeRequest) -> None:
        self._events = events
        self._first = first
        self._builder = ChunkBuilder(req, created=int(time.time()))

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._builder.feed(self._first):
            yield _data(chunk)
        try:
            async for event in self._events:
                for chunk in self._builder.feed(event):
                    yield _data(chunk)
        except ClaudeCodeError as exc:
            # Already streaming: surface it as an upstream failure, never as a short answer.
            raise httpx.RemoteProtocolError(exc.message) from exc
        yield _data(self._builder.usage_chunk())
        yield b"data: [DONE]\n\n"

    async def aclose(self) -> None:
        await self._events.aclose()


def _data(obj: dict[str, Any]) -> bytes:
    return b"data: " + json.dumps(obj, ensure_ascii=False).encode() + b"\n\n"


class ClaudeCodeTransport(httpx.AsyncBaseTransport):
    def __init__(self, executor: ClaudeExecutor | None = None) -> None:
        self.executor: ClaudeExecutor = executor or LocalClaudeExecutor()
        # Lifetime of our cache breakpoint. It has to match what the CLI marks its own blocks
        # with (1h on a subscription, 5m on an API key or past the plan), and only the API knows.
        self._ttls = ["1h", ""]

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/models":
            return await self._models()
        if request.method == "POST" and request.url.path == "/v1/chat/completions":
            body = json.loads(await request.aread())
            try:
                return await self._answer(build_request(body), bool(body.get("stream")))
            except ClaudeCodeError as exc:
                return _error(exc)
        return httpx.Response(404, json={"error": {"message": "not found", "code": "not_found"}})

    async def _models(self) -> httpx.Response:
        status = await self.executor.status()
        if not status["installed"]:
            return _error(ClaudeCodeError(503, "claude_code_missing", "not installed"))
        if not status["logged_in"]:
            return _error(ClaudeCodeError(401, "claude_code_login", "not signed in"))
        data = [{"id": m, "object": "model", "context_length": _CONTEXT_WINDOW} for m in MODELS]
        return httpx.Response(200, json={"object": "list", "data": data})

    async def _answer(self, req: ClaudeRequest, stream: bool) -> httpx.Response:
        for ttl in list(self._ttls):
            try:
                marked = replace(req, content=with_breakpoint_ttl(req.content, ttl))
                response = await self._chat(marked, stream)
            except ClaudeCodeError as exc:
                if "cache_control" not in exc.message:
                    raise
                _log.warning("claude refused our cache breakpoint (ttl=%s): %s", ttl or "5m", exc.message)
                continue
            self._ttls.sort(key=lambda t: t != ttl)  # the one that worked goes first next time
            return response
        # Answering without the conversation cache beats not answering.
        return await self._chat(replace(req, content=without_breakpoint(req.content)), stream)

    async def _chat(self, req: ClaudeRequest, stream: bool) -> httpx.Response:
        events: Any = self.executor.run(req)
        if not stream:
            builder = ChunkBuilder(req, created=int(time.time()))
            async with aclosing(events):
                chunks = [c async for event in events for c in builder.feed(event)]
            return httpx.Response(200, json=collect(chunks, builder.usage()))
        # The first event decides the status: failures before it still get an HTTP error, which
        # is what lets the proxy retry or fall back.
        try:
            first = await anext(events)
        except StopAsyncIteration:
            raise ClaudeCodeError(502, "claude_code_error", "Claude Code gave no answer") from None
        headers = {"content-type": "text/event-stream"}
        return httpx.Response(200, headers=headers, stream=_SSE(events, first, req))

    async def aclose(self) -> None:
        await self.executor.aclose()
