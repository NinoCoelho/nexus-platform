# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Fallback de plano ativo no frame SSE ``done`` (plan card sem tool steps)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import platform_core.config_file as config_file
import platform_core.home as home_module
import platform_core.vault as vault
from platform_core import vault_plans as vp
from platform_core.server.routes._streaming import TurnAccumulator


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    """Temp home + vault + config so nothing touches ~/.nexus-platform."""
    home = tmp_path / "home"
    vroot = home / "vault"
    vroot.mkdir(parents=True)
    monkeypatch.setattr(home_module, "_ROOT", home)
    monkeypatch.setattr(vault, "_VAULT_ROOT", vroot)
    monkeypatch.setattr(config_file, "CONFIG_PATH", home / "config.toml")
    monkeypatch.setattr(config_file, "_cache", None, raising=False)
    return home


def _done_payload(session_id: str) -> dict:
    event = {"type": "done", "session_id": session_id, "reply": "ok", "usage": {"model": "m"}}
    frames = TurnAccumulator().process_event(event)
    assert len(frames) == 1 and frames[0].startswith("event: done\n")
    return json.loads(frames[0].split("data:", 1)[1].strip())


def test_done_frame_carries_active_plan(env):
    path, plan = vp.create_plan(
        "Rotate keys", "ctx", [{"name": "P", "gate": "auto", "steps": ["a"]}], "s1",
    )
    payload = _done_payload("s1")
    assert payload["plan_result"] == {"ok": True, "path": path, "plan": plan.to_dict()}


def test_done_frame_has_no_plan_result_without_active_plan(env):
    vp.create_plan("Other session", "c", [{"name": "P", "steps": ["a"]}], "s2")
    assert "plan_result" not in _done_payload("s1")


@pytest.mark.parametrize("status", ["done", "abandoned"])
def test_done_frame_ignores_terminal_plan(env, status):
    path, plan = vp.create_plan("T", "c", [{"name": "P", "steps": ["a"]}], "s1")
    vp.set_status(plan, status)
    vp.write_plan(path, plan)
    assert "plan_result" not in _done_payload("s1")


def test_done_frame_survives_active_plan_failure(env, monkeypatch):
    import platform_core.vault_plans.store as st

    def boom(sid: str):
        raise RuntimeError("vault unreadable")

    monkeypatch.setattr(st, "active_plan", boom)
    payload = _done_payload("s1")
    assert payload["reply"] == "ok" and "plan_result" not in payload
