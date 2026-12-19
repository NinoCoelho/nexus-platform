# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skill availability: capability tags (§14.1) and declared credentials (§7.1).

Covers the contract the catalog promises:
- a skill whose capability is unavailable is still listed, marked, and the
  agent gets a reason it can relay;
- a skill whose declared credential is not resolved is degraded, and its body
  is never handed out (no tool call with a credential that does not exist);
- a granted platform credential / a locally stored value resolves the skill;
- no credential VALUE ever appears in a tool result.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from platform_core import secrets
from platform_core.agent import prompt_builder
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
    monkeypatch.setattr(prompt_builder, "_migrated", True)
    yield


def _write_skill(root: Path, name: str, front: str = "", body: str = "run the thing") -> Path:
    skill_dir = root / "skills" / name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: does {name} things\n{front}---\n\n{body}\n",
        encoding="utf-8",
    )
    return skill_dir


def _registry(tmp_path: Path) -> SkillRegistry:
    return SkillRegistry(tmp_path / "skills")


def _set_capabilities(monkeypatch, caps: list[str], reasons: dict[str, str] | None = None) -> None:
    monkeypatch.setenv(availability.CAPABILITIES_ENV, ",".join(caps))
    if reasons is not None:
        monkeypatch.setenv(availability.CAPABILITY_REASONS_ENV, json.dumps(reasons))


# ── frontmatter ──────────────────────────────────────────────────────────────


def test_frontmatter_parses_requirements(tmp_path: Path) -> None:
    _write_skill(tmp_path, "remote-dev", "requires: [satellite]\ncredentials: [jira-token]\n")
    skill = _registry(tmp_path).get("remote-dev")
    assert skill.requires == ("satellite",)
    assert skill.credentials == ("jira-token",)


def test_invalid_requires_entry_skips_skill(tmp_path: Path) -> None:
    _write_skill(tmp_path, "typo", "requires: [Satellite App]\n")
    reg = _registry(tmp_path)
    assert "typo" not in reg


def test_invalid_credentials_entry_skips_skill(tmp_path: Path) -> None:
    _write_skill(tmp_path, "bad-cred", "credentials: ['no spaces']\n")
    assert "bad-cred" not in _registry(tmp_path)


# ── capability tags (§14.1) ──────────────────────────────────────────────────


def test_undeclared_host_assumes_local(tmp_path: Path) -> None:
    """Standalone core: the host said nothing, the local tools really exist."""
    _write_skill(tmp_path, "local-dev", "requires: [satellite]\n")
    reg = _registry(tmp_path)
    assert availability.available_capabilities() is None
    assert reg.availability("local-dev").available


def test_missing_capability_is_reported_with_host_reason(tmp_path: Path, monkeypatch) -> None:
    reason = "needs the satellite app — no computer of yours is connected yet"
    _write_skill(tmp_path, "local-dev", "requires: [satellite]\n")
    _set_capabilities(monkeypatch, [], {"satellite": reason})
    reg = _registry(tmp_path)

    state = reg.availability("local-dev")
    assert state.available is False
    assert state.kind == "capability"
    assert state.subject == "satellite"
    assert state.reason == reason


def test_missing_capability_without_reason_gets_default(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "local-dev", "requires: [satellite]\n")
    _set_capabilities(monkeypatch, [])
    state = _registry(tmp_path).availability("local-dev")
    assert state.available is False
    assert "satellite" in (state.reason or "")


def test_declared_capability_is_available(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "local-dev", "requires: [satellite]\n")
    _set_capabilities(monkeypatch, ["satellite"])
    assert _registry(tmp_path).availability("local-dev").available


# ── declared credentials (§7.1) ──────────────────────────────────────────────


def test_missing_credential_degrades_skill(tmp_path: Path) -> None:
    _write_skill(tmp_path, "jira-sync", "credentials: [jira-token]\n")
    state = _registry(tmp_path).availability("jira-sync")
    assert state.available is False
    assert state.kind == "credential"
    assert state.subject == "jira-token"
    assert "Settings → Credentials" in (state.reason or "")
    assert "admin" in (state.reason or "")


def test_platform_grant_resolves_credential(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "jira-sync", "credentials: [jira-token]\n")
    monkeypatch.setenv("NEXUS_PLATFORM_CRED_JIRA_TOKEN", "granted-value")
    assert _registry(tmp_path).availability("jira-sync").available


def test_local_secret_resolves_credential_under_env_form(tmp_path: Path) -> None:
    """A key typed as JIRA_TOKEN in Settings satisfies `credentials: [jira-token]`."""
    _write_skill(tmp_path, "jira-sync", "credentials: [jira-token]\n")
    secrets.set("JIRA_TOKEN", "stored-value")
    assert _registry(tmp_path).availability("jira-sync").available


def test_capability_failure_wins_over_credential(tmp_path: Path, monkeypatch) -> None:
    """Report the outermost gap first: no point asking for a credential the
    skill could not use anyway."""
    _write_skill(tmp_path, "both", "requires: [satellite]\ncredentials: [jira-token]\n")
    _set_capabilities(monkeypatch, [], {"satellite": "needs the satellite app"})
    state = _registry(tmp_path).availability("both")
    assert state.kind == "capability"


def test_resolve_prefers_env_then_platform_then_file(tmp_path: Path, monkeypatch) -> None:
    secrets.set("JIRA_TOKEN", "from-file")
    assert secrets.resolve("JIRA_TOKEN") == "from-file"
    monkeypatch.setenv("NEXUS_PLATFORM_CRED_JIRA_TOKEN", "from-grant")
    assert secrets.resolve("JIRA_TOKEN") == "from-grant"
    monkeypatch.setenv("JIRA_TOKEN", "from-env")
    assert secrets.resolve("JIRA_TOKEN") == "from-env"


def test_placeholder_and_env_name_agree() -> None:
    assert secrets.platform_env_name("jira-token") == "NEXUS_PLATFORM_CRED_JIRA_TOKEN"
    assert availability.credential_placeholder("jira-token") == "$JIRA_TOKEN"


# ── catalog + tools ─────────────────────────────────────────────────────────


def test_prompt_catalog_flags_unavailable_skill(tmp_path: Path, monkeypatch) -> None:
    reason = "needs the satellite app — no computer of yours is connected yet"
    _write_skill(tmp_path, "local-dev", "requires: [satellite]\n")
    _write_skill(tmp_path, "plain")
    _set_capabilities(monkeypatch, [], {"satellite": reason})

    prompt = prompt_builder.build_system_prompt(_registry(tmp_path))

    assert "**plain**" in prompt
    assert "**local-dev** [unavailable]" in prompt
    assert reason in prompt


def test_prompt_catalog_flags_unavailable_credential(tmp_path: Path) -> None:
    _write_skill(tmp_path, "jira-sync", "credentials: [jira-token]\n")
    prompt = prompt_builder.build_system_prompt(_registry(tmp_path))
    assert "[unavailable]" in prompt
    assert "`jira-token`" in prompt


def test_austere_catalog_keeps_the_flag(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "local-dev", "requires: [satellite]\n")
    _set_capabilities(monkeypatch, [], {"satellite": "needs the satellite app"})
    prompt = prompt_builder.build_system_prompt(_registry(tmp_path), profile="minimal")
    assert "- local-dev [unavailable]" in prompt


@pytest.mark.asyncio
async def test_skills_list_reports_availability(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "local-dev", "requires: [satellite]\n")
    _write_skill(tmp_path, "plain")
    _set_capabilities(monkeypatch, [], {"satellite": "needs the satellite app"})

    result = await StateToolHandler(_registry(tmp_path)).invoke("skills_list", {})
    by_name = {entry["name"]: entry for entry in result.data["skills"]}

    assert by_name["plain"]["available"] is True
    assert by_name["local-dev"]["available"] is False
    assert by_name["local-dev"]["unavailable"]["kind"] == "capability"


@pytest.mark.asyncio
async def test_skill_view_refuses_unavailable_skill(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "local-dev", "requires: [satellite]\n", body="SECRET-STEP")
    _set_capabilities(monkeypatch, [], {"satellite": "needs the satellite app"})

    result = await StateToolHandler(_registry(tmp_path)).invoke(
        "skill_view", {"name": "local-dev"}
    )

    assert result.ok is False
    assert result.data["available"] is False
    assert "body" not in result.data
    assert "SECRET-STEP" not in result.to_text()
    assert "needs the satellite app" in (result.error or "")


@pytest.mark.asyncio
async def test_skill_view_serves_available_skill_and_hides_values(tmp_path: Path, monkeypatch) -> None:
    _write_skill(
        tmp_path,
        "jira-sync",
        "credentials: [jira-token]\n",
        body="call http_call with $JIRA_TOKEN",
    )
    monkeypatch.setenv("NEXUS_PLATFORM_CRED_JIRA_TOKEN", "super-secret-value")

    result = await StateToolHandler(_registry(tmp_path)).invoke(
        "skill_view", {"name": "jira-sync"}
    )

    assert result.ok is True
    assert "$JIRA_TOKEN" in result.data["body"]
    assert "super-secret-value" not in result.to_text()


# ── tools (§14.1c) — capability per tool, not only per skill ──────────────────


def test_tools_frontmatter_is_parsed(tmp_path: Path) -> None:
    _write_skill(
        tmp_path, "alpha", front="requires: [satellite]\ntools: [browser, terminal]\n"
    )
    skill = _registry(tmp_path).get("alpha")
    assert skill.tools == ("browser", "terminal")


def test_invalid_tools_entry_skips_skill(tmp_path: Path) -> None:
    _write_skill(tmp_path, "alpha", front="tools: [Not-A-Tool]\n")
    assert "alpha" not in _registry(tmp_path)


def test_bridge_env_absent_means_local_tools(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "alpha", front="requires: [satellite]\ntools: [browser]\n")
    _set_capabilities(monkeypatch, ["satellite"])
    assert _registry(tmp_path).availability("alpha").available


def test_partial_bridge_degrades_by_tool(tmp_path: Path, monkeypatch) -> None:
    """Satellite connected, but the bridge only exposes `terminal`: a skill that asks for
    `browser` cannot be listed as executable — it would become 'tool not found'."""
    _write_skill(tmp_path, "alpha", front="requires: [satellite]\ntools: [browser]\n")
    _set_capabilities(monkeypatch, ["satellite"])
    monkeypatch.setenv(availability.BRIDGE_TOOLS_ENV, "terminal")

    state = _registry(tmp_path).availability("alpha")

    assert state.available is False
    assert state.kind == "tool"
    assert state.subject == "browser"
    assert "browser" in (state.reason or "")


def test_declared_tool_present_in_partial_bridge_runs(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "alpha", front="requires: [satellite]\ntools: [terminal]\n")
    _set_capabilities(monkeypatch, ["satellite"])
    monkeypatch.setenv(availability.BRIDGE_TOOLS_ENV, "terminal,browser")
    assert _registry(tmp_path).availability("alpha").available


# ── live state (§14.1b) — satellite connects mid-session ───────────────


def _write_state(path: Path, caps: list[str], reasons: dict | None = None) -> None:
    payload = {"capabilities": caps, "reasons": reasons or {}}
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_state_file_wins_over_env(tmp_path: Path, monkeypatch) -> None:
    """The env freezes the spawn decision; the file is what changes in production."""
    _set_capabilities(monkeypatch, ["satellite"])  # spawn said: available
    state_file = tmp_path / "capability-state.json"
    _write_state(
        state_file, [], {"satellite": "satellite went offline mid-session"}
    )
    monkeypatch.setenv(availability.CAPABILITY_STATE_ENV, str(state_file))
    availability._state_cache = None

    state = availability.check(("satellite",))

    assert state.available is False
    assert "went offline" in (state.reason or "")


def test_state_file_reread_after_supervisor_rewrite(tmp_path: Path, monkeypatch) -> None:
    state_file = tmp_path / "capability-state.json"
    monkeypatch.setenv(availability.CAPABILITY_STATE_ENV, str(state_file))
    availability._state_cache = None

    _write_state(state_file, [])
    state = availability.check(("satellite",))
    assert state.available is False

    # The supervisor rewrites the file when the satellite connects — same route,
    # new content. mtime/size change, the cache invalidates.
    _write_state(state_file, ["satellite"])
    st = state_file.stat()
    os.utime(state_file, ns=(st.st_atime_ns + 1_000_000, st.st_mtime_ns + 1_000_000))

    assert availability.check(("satellite",)).available is True


def test_state_file_missing_falls_back_to_env(tmp_path: Path, monkeypatch) -> None:
    _set_capabilities(monkeypatch, ["satellite"])
    monkeypatch.setenv(availability.CAPABILITY_STATE_ENV, str(tmp_path / "nope.json"))
    availability._state_cache = None
    assert availability.check(("satellite",)).available is True


def test_malformed_state_file_falls_back_to_env(tmp_path: Path, monkeypatch) -> None:
    _set_capabilities(monkeypatch, [], {"satellite": "offline"})
    state_file = tmp_path / "capability-state.json"
    state_file.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv(availability.CAPABILITY_STATE_ENV, str(state_file))
    availability._state_cache = None
    assert availability.check(("satellite",)).available is False


# ── per-user overrides (§14.1) — a disabled skill disappears from the catalog ────────


def test_disabled_skill_leaves_the_catalog(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "alpha", front="")
    _write_skill(tmp_path, "beta", front="")
    monkeypatch.setenv(availability.DISABLED_SKILLS_ENV, "alpha")

    registry = _registry(tmp_path)

    assert [s.name for s in registry.list()] == ["beta"]
    assert [n for n, _ in registry.descriptions()] == ["beta"]
    assert "alpha" not in registry


async def test_disabled_skill_view_has_its_own_message(tmp_path: Path, monkeypatch) -> None:
    """Disabled ≠ unavailable: own message, no body, no [unavailable]."""
    _write_skill(tmp_path, "alpha", front="requires: [satellite]\n")
    monkeypatch.setenv(availability.DISABLED_SKILLS_ENV, "alpha")

    result = await StateToolHandler(_registry(tmp_path)).invoke("skill_view", {"name": "alpha"})

    assert result.ok is False
    assert result.data == {"name": "alpha", "disabled": True}
    assert "Minhas skills" in (result.error or "")


def test_disabled_skill_state_file_path(tmp_path: Path, monkeypatch) -> None:
    """Mesmo mecanismo do estado vivo: arquivo ganha disabled_skills."""
    _write_skill(tmp_path, "alpha", front="")
    state_file = tmp_path / "state.json"
    state_file.write_text(
        json.dumps({"capabilities": [], "reasons": {}, "disabled_skills": ["alpha"]}),
        encoding="utf-8",
    )
    monkeypatch.setenv(availability.CAPABILITY_STATE_ENV, str(state_file))
    availability._state_cache = None

    registry = _registry(tmp_path)
    assert registry.list() == []
    assert availability.is_disabled("alpha") and not availability.is_disabled("ghost")


def test_disabled_wins_over_unavailable_in_list(tmp_path: Path, monkeypatch) -> None:
    """A disabled skill does not even show up as [unavailable] — it vanishes."""
    _write_skill(tmp_path, "alpha", front="requires: [satellite]\n")
    _set_capabilities(monkeypatch, [], {"satellite": "offline"})
    monkeypatch.setenv(availability.DISABLED_SKILLS_ENV, "alpha")

    entries = _registry(tmp_path).list()
    assert [s.name for s in entries] == []


@pytest.mark.asyncio
async def test_skills_list_omits_disabled(tmp_path: Path, monkeypatch) -> None:
    _write_skill(tmp_path, "alpha", front="")
    _write_skill(tmp_path, "beta", front="")
    monkeypatch.setenv(availability.DISABLED_SKILLS_ENV, "beta")

    result = await StateToolHandler(_registry(tmp_path)).invoke("skills_list", {})

    names = [e["name"] for e in result.data["skills"]]
    assert names == ["alpha"]


def test_bot_persona_is_followed_by_platform_precedence_line(tmp_path: Path) -> None:
    from types import SimpleNamespace

    project = SimpleNamespace(
        name="Ops", handle="ops", persona="You are Ops, a sysadmin.", description="",
        instructions="", vault_path="ops",
    )
    prompt = prompt_builder.build_system_prompt(_registry(tmp_path), project=project)
    persona_at = prompt.index("You are Ops, a sysadmin.")
    rule_at = prompt.index("The persona sets role and style only")
    assert rule_at > persona_at
    assert "never ssh/tailscale probing" in prompt


def test_bot_builder_skill_is_bundled_and_valid() -> None:
    skill = Path(__file__).resolve().parents[1] / "skills" / "bot-builder" / "SKILL.md"
    head = skill.read_text(encoding="utf-8").split("---")[1]
    assert "name: bot-builder" in head and "description:" in head
