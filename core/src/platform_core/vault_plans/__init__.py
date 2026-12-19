# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Vault plan files (``plans/<yyyy-mm-dd>-<slug>.md``): parser + store."""

from .models import (
    ACTIVE_STATUSES,
    GATES,
    PLAN_STATUSES,
    STEP_STATUSES,
    Phase,
    Plan,
    Step,
)
from .parser import parse, serialize
from .store import (
    PLANS_DIR,
    active_plan,
    advance_phase,
    append_log,
    approve_phase,
    build_plan,
    create_plan,
    list_plan_paths,
    read_plan,
    resolve_path,
    revise_plan,
    set_status,
    update_step,
    write_plan,
)

__all__ = [
    "ACTIVE_STATUSES", "GATES", "PLAN_STATUSES", "STEP_STATUSES", "PLANS_DIR",
    "Phase", "Plan", "Step", "parse", "serialize", "active_plan", "advance_phase",
    "approve_phase",
    "append_log", "build_plan", "create_plan", "list_plan_paths", "read_plan",
    "resolve_path", "revise_plan", "set_status", "update_step", "write_plan",
]
