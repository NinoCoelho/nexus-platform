# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dashboards (vault-defined, publishable). Distinct from the legacy per-folder dashboard."""

from .gateway_sink import GatewaySink
from .model import Dashboard, DashboardError, Widget, load_yaml
from .publisher import DashboardPublisher, NullSink, SnapshotSink
from .service import DashboardService
from .snapshot import build_snapshot

__all__ = [
    "Dashboard", "DashboardError", "DashboardPublisher", "DashboardService", "GatewaySink", "NullSink",
    "SnapshotSink", "Widget", "build_snapshot", "load_yaml",
]
