# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Workflow cron trigger — heartbeat driver.

Looks the service up through ``platform_core.server.workflow_wiring`` at call
time instead of holding its own reference: the registry loads drivers by file
path, so a module-level setter here would be a *different* module object from
the one the server imported.
"""

from __future__ import annotations

import logging
from typing import Any

from loom.heartbeat import HeartbeatDriver, HeartbeatEvent

log = logging.getLogger(__name__)


class Driver(HeartbeatDriver):
    async def check(self, state: dict[str, Any]) -> tuple[list[HeartbeatEvent], dict[str, Any]]:
        try:
            from platform_core.server.workflow_wiring import get_service

            svc = get_service()
            if svc is not None:
                await svc.cron_tick()  # starts runs detached; returns fast
        except Exception:
            log.exception("workflow cron tick failed")
        return [], state
