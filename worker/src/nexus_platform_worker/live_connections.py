# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Live connections: the gateway pushes the admin-defined overlay over UDS.

Counterpart of ``live_credentials``: ``PUT /internal/connections`` replaces the
in-memory overlay (``platform_core.connections.overlay``) and hot-reloads MCP so
the new/removed servers appear without restarting the worker. Memory-only.
"""

from __future__ import annotations

import logging
from typing import Any

# Module-level on purpose: with ``from __future__ import annotations`` FastAPI resolves the
# route's annotations from module globals, so a function-local ``Request`` import makes it
# treat ``request`` as a query parameter (HTTP 422).
from fastapi import Body, HTTPException, Request

log = logging.getLogger(__name__)


def register(app: Any) -> None:
    from platform_core.connections import overlay
    from platform_core.server.routes.mcp import hot_reload

    async def put_connections(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        servers = payload.get("servers")
        diff = overlay.set_managed(servers if isinstance(servers, dict) else {})
        try:
            reload = await hot_reload(request)
        except HTTPException as e:  # agent not ready yet: the spawn env covers startup
            log.info("connections: overlay set, reload deferred (%s)", e.detail)
            return {**diff, "reloaded": False}
        return {**diff, "reloaded": True, "tool_count": reload.get("tool_count", 0)}

    app.add_api_route("/internal/connections", put_connections, methods=["PUT"], include_in_schema=False)
