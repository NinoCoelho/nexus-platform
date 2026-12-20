# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Live shared-folder mounts: the gateway pushes the user's grants over UDS.

``PUT /internal/shared-mounts`` replaces the in-memory mount set
(``platform_core.shared_mounts``). Memory-only; the gateway is the ACL authority.
"""

from __future__ import annotations

from typing import Any

from fastapi import Body, Request


def register(app: Any) -> None:
    from platform_core import shared_mounts

    async def put_shared_mounts(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        return shared_mounts.set_mounts(payload.get("mounts"))

    async def put_shared_skills(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        from platform_core.skills import shared_sources

        diff = shared_sources.set_sources(payload.get("skills"))
        registry = getattr(request.app.state, "registry", None)
        if registry is not None:
            registry.reload()
        return diff

    app.add_api_route("/internal/shared-skills", put_shared_skills, methods=["PUT"], include_in_schema=False)
    app.add_api_route("/internal/shared-mounts", put_shared_mounts, methods=["PUT"], include_in_schema=False)
