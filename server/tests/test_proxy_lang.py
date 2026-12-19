# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Gateway: ``X-Nexus-Lang`` vem da conta autenticada (nunca do cliente)."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from nexus_platform_server import proxy


class _Body(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"{}"


def _app(language, seen: list) -> FastAPI:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("x-nexus-lang"))
        return httpx.Response(200, stream=_Body())

    handle = SimpleNamespace(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://w"),
        active_streams=0,
    )

    class _Sup:
        async def ensure(self, user_id):
            return handle

        def touch(self, h):
            pass

    app = FastAPI()
    app.include_router(proxy.router)
    app.state.platform = SimpleNamespace(
        auth=SimpleNamespace(principal_from_bearer=lambda r: SimpleNamespace(user_id="u1")),
        supervisor=_Sup(),
        store=SimpleNamespace(get_user=lambda uid: {"id": uid, "language": language}),
    )
    return app


async def _get(app, headers=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        return await c.get("/api/sessions", headers=headers)


@pytest.mark.parametrize("lang", ["pt", "en", "es"])
async def test_header_added_from_account(lang):
    seen: list = []
    await _get(_app(lang, seen))
    assert seen == [lang]


async def test_header_omitted_when_language_null_or_invalid():
    seen: list = []
    await _get(_app(None, seen))
    await _get(_app("xx", seen))
    assert seen == [None, None]


async def test_client_supplied_header_is_not_forwarded():
    seen: list = []
    await _get(_app(None, seen), headers={"X-Nexus-Lang": "es"})
    assert seen == [None]
