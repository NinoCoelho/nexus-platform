# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Validator rules for ``model`` / ``reasoning`` on agent stages."""

from __future__ import annotations

from platform_core.workflows.model import ManifestError, load_yaml


def _errs(stage: str) -> list[str]:
    try:
        load_yaml(f"id: w\ntriggers: [{{type: manual}}]\nstages:\n  - {stage}\n")
    except ManifestError as e:
        return str(e).split("; ")
    return []


def test_agent_stage_accepts_model_and_reasoning():
    assert _errs('{id: a, type: agent, goal: "x", model: glm-5.3, reasoning: Medium}') == []


def test_reasoning_must_be_a_known_level():
    errs = _errs('{id: a, type: agent, goal: "x", reasoning: turbo}')
    assert any("'reasoning' must be one of" in e for e in errs)


def test_model_must_be_a_non_empty_string():
    assert any("'model' must be" in e for e in _errs('{id: a, type: agent, goal: "x", model: ""}'))


def test_model_and_reasoning_are_agent_only():
    errs = _errs('{id: a, type: wait, seconds: 1, model: m, reasoning: low}')
    assert any("'model' is only valid on agent stages" in e for e in errs)
    assert any("'reasoning' is only valid on agent stages" in e for e in errs)
