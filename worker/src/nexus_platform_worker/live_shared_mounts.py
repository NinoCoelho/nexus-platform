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


def _reindex_in_background() -> None:
    """Mounts changed: make the new folders searchable (and drop revoked ones) off the request path."""
    import threading

    def run() -> None:
        try:
            from platform_core import vault_search

            vault_search.rebuild_from_disk()
        except Exception:  # noqa: BLE001 — reindex runs in a background thread; log and move on
            import logging

            logging.getLogger(__name__).warning("shared mounts: reindex failed", exc_info=True)

    threading.Thread(target=run, name="shared-mounts-reindex", daemon=True).start()


def register(app: Any) -> None:
    from platform_core import shared_mounts

    async def put_shared_mounts(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        diff = shared_mounts.set_mounts(payload.get("mounts"))
        if diff["added"] or diff["removed"]:
            from platform_core import vault_datatable_index

            vault_datatable_index.invalidate_cache()  # Apps list must gain/lose the shared tables
            _reindex_in_background()
        return diff

    async def put_shared_skills(request: Request, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        from platform_core.skills import shared_sources

        diff = shared_sources.set_sources(payload.get("skills"))
        registry = getattr(request.app.state, "registry", None)
        if registry is not None:
            registry.reload()
        return diff

    async def reload_skills(request: Request) -> dict[str, Any]:
        registry = getattr(request.app.state, "registry", None)
        if registry is not None:
            registry.reload()
        return {"ok": True}

    app.add_api_route("/internal/reload-skills", reload_skills, methods=["POST"], include_in_schema=False)
    app.add_api_route("/internal/shared-skills", put_shared_skills, methods=["PUT"], include_in_schema=False)
    app.add_api_route("/internal/shared-mounts", put_shared_mounts, methods=["PUT"], include_in_schema=False)
