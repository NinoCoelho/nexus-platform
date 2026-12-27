# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``shared_folder`` agent tool: list the shared folders the user can use and ask a folder's
owner for access. The worker never decides access: it calls the gateway with the ephemeral
instance token, which resolves the user who owns this worker."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

log = logging.getLogger(__name__)

DESCRIPTION = (
    "Shared folders are vault folders that several users work in, mounted at `Shared/<name>/`. "
    "action=list shows the ones you can use and your role (reader|editor|manager). "
    "action=request_access asks the folder's owner for access when a write/read under `Shared/<name>/` "
    "is refused or the folder is not listed: pass `name` and the `role` needed (editor to write). "
    "The owner is notified and decides; tell the user the request is pending and to retry after approval. "
    "Never write to `Shared/<name>/` for a folder that is not listed: it would not be shared."
)


def make_handler(gateway_url: str, instance_token: str):
    async def _call(path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{gateway_url}{path}", headers={"Authorization": f"Bearer {instance_token}"}, json=body,
                )
            data = resp.json()
        except Exception as exc:  # noqa: BLE001 — any transport/JSON failure becomes a tool error result
            return {"ok": False, "error": f"gateway unreachable: {type(exc).__name__}"}
        return data if isinstance(data, dict) else {"ok": False, "error": f"HTTP {resp.status_code}"}

    async def _shared_folder(args: dict[str, Any]) -> str:
        action = str(args.get("action") or "").strip()
        if action == "list":
            return json.dumps(await _call("/internal/shared/list", {}), ensure_ascii=False)
        if action == "request_access":
            name = str(args.get("name") or "").strip()
            if not name:
                return json.dumps({"ok": False, "error": "name is required"})
            data = await _call("/internal/shared/request-access", {
                "name": name, "role": str(args.get("role") or "editor"),
                "note": str(args.get("note") or "")[:500],
            })
            return json.dumps(data, ensure_ascii=False)
        return json.dumps({"ok": False, "error": "action must be list or request_access"})

    return _shared_folder


def register_shared_tools(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
    from platform_core.agent.llm import ToolSpec

    if not gateway_url or registry.has("shared_folder"):
        return False
    spec = ToolSpec(
        name="shared_folder",
        description=DESCRIPTION,
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "request_access"]},
                "name": {"type": "string", "description": "Shared folder name (for request_access)."},
                "role": {"type": "string", "enum": ["reader", "editor", "manager"],
                         "description": "Role needed (default editor)."},
                "note": {"type": "string", "description": "Why access is needed (shown to the owner)."},
            },
            "required": ["action"],
        },
    )
    try:
        registry.register(_SimpleToolHandler(spec, make_handler(gateway_url, instance_token)))
    except Exception:
        log.exception("shared_folder: failed to register the tool")
        return False
    return True


def install_assignment_hook(gateway_url: str, instance_token: str) -> None:
    """Lets core's kanban/calendar writers ask the gateway who may be assigned what, and notify.

    Synchronous on purpose (core's writers are sync); the dry-run happens before the write and
    is bounded by a short timeout so a slow gateway never hangs a tool call."""
    from platform_core import assignments

    def _hook(payload: dict[str, Any]) -> dict[str, Any]:
        resp = httpx.post(
            f"{gateway_url}/internal/shared/assign", json=payload, timeout=8.0,
            headers={"Authorization": f"Bearer {instance_token}"},
        )
        data = resp.json()
        if resp.status_code != 200 or not isinstance(data, dict) or not data.get("ok"):
            raise RuntimeError(f"HTTP {resp.status_code}")
        return data

    assignments.set_hook(_hook)


def install_notice_sender(gateway_url: str, instance_token: str) -> None:
    """Lets core's outbox hand its on-screen notices to the gateway."""
    from platform_core.server.services import bot_messages

    async def _send(op: str, payload: dict[str, Any]) -> bool:
        path = "/internal/notices/resolve" if op == "resolve" else "/internal/notices"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{gateway_url}{path}", json=payload,
                headers={"Authorization": f"Bearer {instance_token}"},
            )
        # A refused notice will be refused again: only transient failures are retried.
        return resp.status_code == 200 or resp.status_code in (400, 404, 413, 422)

    bot_messages.set_sender(_send)
