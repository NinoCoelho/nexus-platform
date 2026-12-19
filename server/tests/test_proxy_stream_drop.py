# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Worker cai no meio de um stream proxied (reinício forçado): sem exceção no ASGI."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from nexus_platform_server import proxy


class _Dying(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"event: ping\ndata: {}\n\n"
        raise httpx.ReadError("")  # str() vazio, como no httpx real


def _app(handler) -> FastAPI:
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
    )
    app.state.handle = handle
    return app


async def test_stream_drop_midway_ends_quietly_and_releases_stream_count():
    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_Dying())

    app = _app(handler)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/chat/s1/events")
    assert r.status_code == 200
    assert b"event: ping" in r.content  # o que chegou antes da queda é entregue
    assert app.state.handle.active_streams == 0  # não vaza o contador do worker
