# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""`runs_on` no frontmatter das skills + skill ativa por sessão."""

from __future__ import annotations

import pytest

from platform_core.skills import active
from platform_core.skills.registry import _parse_runs_on


def test_default_is_device_for_satellite_or_machine_tools():
    assert _parse_runs_on(None, requires=("satellite",), tools=()) == "device"
    assert _parse_runs_on(None, requires=(), tools=("terminal",)) == "device"
    assert _parse_runs_on("", requires=(), tools=()) == "any"


@pytest.mark.parametrize("value", ["any", "server", "device", " ANY "])
def test_explicit_values(value):
    assert _parse_runs_on(value, requires=("satellite",), tools=("terminal",)) == value.strip().lower()


@pytest.mark.parametrize("value", ["cloud", 3, ["any"]])
def test_invalid_value_is_rejected(value):
    with pytest.raises(ValueError):
        _parse_runs_on(value, requires=(), tools=())


def test_active_skill_is_last_viewed_per_session():
    active.note("s1", "any")
    active.note("s2", "device")
    assert active.runs_on("s1") == "any" and active.runs_on("s2") == "device"
    active.note("s1", "device")
    assert active.runs_on("s1") == "device"
    assert active.runs_on("") is None and active.runs_on("nope") is None
    active.clear("s1"); active.clear("s2")
    assert active.runs_on("s1") is None
