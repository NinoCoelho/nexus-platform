# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""GET /sessions listing carries a last-user-message preview; the LLM client
tags requests with the current session id (gateway attributes usage)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from loom.hitl.broker import CURRENT_SESSION_ID

from platform_core.agent.llm import ChatMessage, Role
from platform_core.agent.llm.openai import SESSION_ID_HEADER, OpenAIProvider
from platform_core.server.session_store import SessionStore


def test_list_returns_last_user_preview(tmp_path: Path) -> None:
    store = SessionStore(db_path=tmp_path / "s.sqlite")
    s = store.create()
    store.replace_history(s.id, [
        ChatMessage(role=Role.USER, content="primeira"),
        ChatMessage(role=Role.ASSISTANT, content="resp"),
        ChatMessage(role=Role.USER, content="x" * 500),
    ])
    empty = store.create()
    got = {r.id: r for r in store.list(50, 0)}
    assert got[s.id].last_message_preview == "x" * 139 + "…"
    assert got[empty.id].last_message_preview == ""


def test_llm_client_sends_session_header() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    class _Auth:
        async def headers(self) -> dict[str, str]:
            return {}

    p = OpenAIProvider(base_url="http://x/v1", auth=_Auth(), model="m")
    p._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def go() -> None:
        tok = CURRENT_SESSION_ID.set("sess-42")
        try:
            await p.chat([ChatMessage(role=Role.USER, content="hi")])
        finally:
            CURRENT_SESSION_ID.reset(tok)
        await p.chat([ChatMessage(role=Role.USER, content="hi")])

    asyncio.run(go())
    assert seen[0].headers[SESSION_ID_HEADER] == "sess-42"
    assert SESSION_ID_HEADER not in seen[1].headers
