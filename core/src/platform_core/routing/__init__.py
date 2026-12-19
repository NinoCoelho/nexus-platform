# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Model routing system for intelligent model selection based on rules."""

from __future__ import annotations

from .cost_tracker import CostTracker, CostEntry, CostWindow
from .model_router import ModelRouter, RoutingRule, RuleCondition, MatchType, RoutingContext

__all__ = [
    "CostTracker",
    "CostEntry",
    "CostWindow",
    "ModelRouter",
    "RoutingContext",
    "RoutingRule",
    "RuleCondition",
    "MatchType",
]
