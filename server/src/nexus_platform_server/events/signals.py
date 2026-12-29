# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""An admin change (group, connector configuration, connection) may lift a block."""

from __future__ import annotations

from typing import Any


class ReleaseAfterAdminChange:
    """Plain ASGI (no response buffering): after a successful write under ``/admin/``."""

    def __init__(self, app: Any, *, events: Any) -> None:
        self.app = app
        self.events = events

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if (scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS")
                or not scope["path"].startswith("/admin/")):
            await self.app(scope, receive, send)
            return
        status = 500

        async def watch(message: Any) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, watch)
        if status < 300:
            for prefix in ("policy:", "conn:"):
                self.events.release(prefix)
