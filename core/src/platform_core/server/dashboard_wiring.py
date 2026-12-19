# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Late-bound wiring of the dashboard service and publisher into the running server."""

from __future__ import annotations

import logging
import os
from typing import Any

from ..dashboards.gateway_sink import GatewaySink
from ..dashboards.publisher import DashboardPublisher
from ..dashboards.service import DashboardService
from ..dashboards.approvals import ApprovalStore
from ..home import root as home_root
from ..home import vault_root

log = logging.getLogger(__name__)


def _gateway_sink() -> GatewaySink | None:
    base = os.environ.get("NEXUS_PLATFORM_GATEWAY_URL", "").strip()
    token = os.environ.get("NEXUS_INSTANCE_TOKEN", "").strip()
    if base and token:
        return GatewaySink(base, token)
    return None


async def _republish(pub: DashboardPublisher, svc: DashboardService) -> None:
    """Give the gateway the current snapshot of every already-published dashboard."""
    for item in svc.list():
        if not item.get("valid") or item.get("effective_access") == "private":
            continue
        try:
            await pub.publish(item["id"])
        except Exception:  # noqa: BLE001 — one bad dashboard must not block the rest
            log.exception("dashboard republish failed: %s", item.get("id"))


async def start_dashboards(app: Any, agent: Any | None = None) -> DashboardService | None:
    try:
        from .. import host_policy

        svc = DashboardService(
            vault_root,
            allowed=lambda: host_policy.feature_allowed("can_dashboards"),
            approvals=ApprovalStore(home_root() / "dashboards.db"),  # outside the vault: agent can't write it
        )
        app.state.dashboard_service = svc
        if agent is not None:  # late-bound getters for the agent tool
            agent._handlers.dashboard_service_getter = lambda: getattr(app.state, "dashboard_service", None)
            agent._handlers.dashboard_publisher_getter = lambda: getattr(app.state, "dashboard_publisher", None)
        log.info("dashboard service started")
    except Exception:  # noqa: BLE001 — never block server boot
        log.exception("dashboard service failed to start; dashboards disabled")
        return None
    try:
        sink = _gateway_sink()
        pub = DashboardPublisher(svc, sink)  # sink None -> NullSink (standalone)
        await pub.start()
        app.state.dashboard_publisher = pub
        if sink is not None and svc.allowed():
            pub.spawn(_republish(pub, svc), background=True)  # don't block boot on a slow gateway
        log.info("dashboard publisher started (%s)", "gateway" if sink else "standalone")
    except Exception:  # noqa: BLE001
        log.exception("dashboard publisher failed to start; publishing disabled")
    return svc


async def stop_dashboards(app: Any) -> None:
    pub = getattr(app.state, "dashboard_publisher", None)
    if pub is None:
        return
    try:
        await pub.stop()
    except Exception:  # noqa: BLE001
        log.exception("dashboard publisher failed to stop")
