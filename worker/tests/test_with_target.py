# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""`with_target`: the schema of the machine tools gains `target` without mutating the original spec."""

from __future__ import annotations

from loom.types import ToolSpec
from nexus_platform_worker.local_tools import with_target


def _spec() -> ToolSpec:
    return ToolSpec(
        name="terminal",
        description="d",
        parameters={"type": "object", "properties": {"command": {"type": "string"}}},
    )


def test_adds_optional_target_without_mutating_original():
    spec = _spec()
    out = with_target(spec)
    assert "target" in out.parameters["properties"]
    assert "target" not in spec.parameters["properties"]
    assert "target" not in out.parameters.get("required", [])
    assert out.name == "terminal" and out.description == "d"


def test_idempotent():
    once = with_target(_spec())
    assert with_target(once) is once
