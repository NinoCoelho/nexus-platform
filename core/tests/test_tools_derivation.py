# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tools derived from the skill body (§14.1c) when frontmatter declares none.

A skill whose frontmatter is silent about ``tools:`` still drives machine
tools — the body mentions them by name, and a mention is a dependency. The
contract pinned here:

- derived tools come from the body only (description never scanned), sorted
  and deduplicated, over the fixed machine-tool set;
- an explicit ``tools:`` frontmatter wins — no merge with the body;
- derived tools participate in availability, so a partial bridge degrades the
  skill with kind="tool" — in skills_list as in registry.availability().
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from platform_core import secrets
from platform_core.skills import availability
from platform_core.skills.registry import SkillRegistry
from platform_core.tools.state_tool import StateToolHandler


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path: Path):
    """No bundled-seed, no real home, no leaked platform env."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NEXUS_BUILTIN_SKILLS_DIR", str(tmp_path / "bundled"))
    monkeypatch.setattr(secrets, "SECRETS_PATH", tmp_path / "secrets.toml")
    for key in list(os.environ):
        if key.startswith("NEXUS_PLATFORM_"):
            monkeypatch.delenv(key, raising=False)
    yield


def _write_skill(
    root: Path,
    name: str,
    front: str = "",
    body: str = "run the thing",
    description: str = "",
) -> Path:
    desc = description or f"does {name} things"
    skill_dir = root / "skills" / name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {desc}\n{front}---\n\n{body}\n",
        encoding="utf-8",
    )
    return skill_dir


def _registry(tmp_path: Path) -> SkillRegistry:
    return SkillRegistry(tmp_path / "skills")


# ── derivação do corpo ───────────────────────────────────────────────────────


def test_tools_derived_from_body(tmp_path: Path, monkeypatch) -> None:
    _write_skill(
        tmp_path,
        "watcher",
        body=(
            "Open the dashboard with the browser tool. "
            "The browser must stay signed in for the whole run."
        ),
    )
    reg = _registry(tmp_path)

    assert reg.get("watcher").tools == ("browser",)

    monkeypatch.setenv(availability.BRIDGE_TOOLS_ENV, "terminal")
    state = reg.availability("watcher")
    assert state.available is False
    assert state.kind == "tool"
    assert state.subject == "browser"


def test_declared_tools_win_over_body(tmp_path: Path) -> None:
    _write_skill(
        tmp_path,
        "sheller",
        front="tools: [terminal]\n",
        body="Check the site with the browser, then restart the service.",
    )
    assert _registry(tmp_path).get("sheller").tools == ("terminal",)


def test_body_without_mentions_derives_nothing(tmp_path: Path) -> None:
    _write_skill(tmp_path, "plain", body="Summarize yesterday's notes.")
    assert _registry(tmp_path).get("plain").tools == ()


def test_description_is_never_scanned(tmp_path: Path) -> None:
    _write_skill(
        tmp_path,
        "desc-only",
        body="Read the notes and summarize.",
        description="Browse the web with the browser tool.",
    )
    assert _registry(tmp_path).get("desc-only").tools == ()


def test_derived_tools_sorted_and_deduplicated(tmp_path: Path) -> None:
    _write_skill(
        tmp_path,
        "orchestrator",
        body=(
            "Hand the task to agent_delegate, poll delegate_status twice, "
            "acp_call the satellite and browser the report."
        ),
    )
    skill = _registry(tmp_path).get("orchestrator")
    assert skill.tools == ("acp_call", "agent_delegate", "browser", "delegate_status")


# ── indisponibilidade derivada no catálogo ───────────────────────────────────


@pytest.mark.asyncio
async def test_skills_list_reflects_derived_unavailability(
    tmp_path: Path, monkeypatch
) -> None:
    _write_skill(tmp_path, "watcher", body="Open the browser and read the dashboard.")
    _write_skill(tmp_path, "plain")
    monkeypatch.setenv(availability.BRIDGE_TOOLS_ENV, "terminal")

    result = await StateToolHandler(_registry(tmp_path)).invoke("skills_list", {})
    by_name = {entry["name"]: entry for entry in result.data["skills"]}

    assert by_name["watcher"]["available"] is False
    assert by_name["watcher"]["unavailable"]["kind"] == "tool"
    assert by_name["watcher"]["unavailable"]["subject"] == "browser"
    assert by_name["plain"]["available"] is True
