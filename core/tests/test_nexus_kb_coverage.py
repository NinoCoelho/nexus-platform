# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The bundled knowledge base must keep up with the platform.

``core/skills/nexus/knowledge.md`` is what ``nexus_kb_search`` answers from. It once lacked
whole features (sandbox, satellite, desktop control, workflows...), so the agent could
not explain them. These tests fail when a registered tool, a group flag or a config
section ships without a mention, and when key questions stop retrieving the right section.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from platform_core.tools import nexus_kb

CORE = Path(__file__).resolve().parents[1]
REPO = CORE.parent
KB = CORE / "skills" / "nexus" / "knowledge.md"
SRC = CORE / "src" / "platform_core"
GATEWAY = REPO / "server" / "src" / "nexus_platform_server"

# Tools registered by the worker/host (or loom) rather than via a ToolSpec in tools/.
HOST_TOOLS = (
    "terminal", "terminal_job", "filesystem", "net_check", "sys_check", "socket", "list_devices",
    "desktop_observe", "desktop_act", "tool_search", "ask_user", "notify_user", "page", "browser",
    "site_credentials", "skill_manage", "skills_list", "skill_view", "spawn_subagents",
    "web_search", "web_scrape", "edit_profile", "kb_search", "kb_read", "kb_propose",
    "m365_mail", "m365_calendar", "m365_sharepoint", "m365_teams", "m365_excel", "m365_tasks", "m365_people", "m365_meetings",
    "gmail", "gcalendar", "gdrive", "gsheets", "gtasks", "gpeople", "gchat",
)
# Internal tools that are not agent-facing documentation material.
IGNORED_TOOLS: frozenset[str] = frozenset()

CONFIG_SECTIONS = (
    "[agent]", "[graphrag]", "[search]", "[scrape]", "[transcription]", "[tts]", "[vault]", "[dream]",
    "[delegate]", "[mcp]", "[coordinator]", "[browser]", "[routing]", "[modes", "[workers]", "[terminal]",
)


@pytest.fixture(scope="module")
def kb_text() -> str:
    return KB.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def sections(kb_text: str) -> list[tuple[str, str]]:
    return nexus_kb._split_sections(kb_text)


def _spec_tool_names() -> set[str]:
    names: set[str] = set()
    for path in (SRC / "tools").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        names.update(re.findall(r"ToolSpec\(\s*name=\"([a-z_]+)\"", text))
    return names


def _flags() -> set[str]:
    flags: set[str] = set()
    for path in (GATEWAY / "capabilities.py", SRC / "host_policy.py"):
        flags.update(re.findall(r"\bcan_[a-z_]+\b", path.read_text(encoding="utf-8")))
    return {f for f in flags if not f.endswith("_")}


def test_kb_is_parseable_and_every_section_has_keywords(sections) -> None:
    assert len(sections) >= 60
    missing = [h for h, body in sections if "Keywords:" not in body]
    assert not missing, f"sections without a Keywords: line: {missing}"


def test_section_headers_are_unique(sections) -> None:
    headers = [h for h, _ in sections]
    assert len(headers) == len(set(headers))


def test_every_agent_tool_is_documented(kb_text: str) -> None:
    tools = (_spec_tool_names() | set(HOST_TOOLS)) - IGNORED_TOOLS
    assert len(tools) > 30, "tool discovery regex found too few tools; update the test"
    missing = sorted(t for t in tools if t not in kb_text)
    assert not missing, f"tools missing from knowledge.md: {missing}"


def test_every_group_flag_is_documented(kb_text: str) -> None:
    flags = _flags()
    assert {"can_desktop", "can_workflows", "can_dashboards", "can_satellite"} <= flags
    missing = sorted(f for f in flags if f not in kb_text)
    assert not missing, f"group flags missing from knowledge.md: {missing}"


def test_every_config_section_is_documented(kb_text: str) -> None:
    missing = [s for s in CONFIG_SECTIONS if s not in kb_text]
    assert not missing, f"config sections missing from knowledge.md: {missing}"


# question -> substring expected in one of the top-3 section headers
RANKING = (
    ("sandbox", "sandbox"),
    ("o que é o sandbox", "sandbox"),
    ("workspace_transfer pptx vault", "workspace_transfer"),
    ("server_terminal_unavailable", "server terminal"),
    ("device_offline", "satellite"),
    ("ambiguous_target", "multiple computers"),
    ("pair satellite linux install", "satellite"),
    ("can_desktop", "desktop"),
    ("away mode modo ausente", "away mode"),
    ("platform.toml workers cap idle", "platform.toml"),
    ("jwt_ttl_minutes", "first run"),
    ("plan mode execute", "mode"),
    ("tool_search hidden tools", "discovery"),
    ("publicar dashboard slug", "dashboard"),
    ("workflow trigger cron", "workflow"),
    ("mcp oauth server", "mcp"),
    ("auto_compact_threshold_pct", "context"),
    ("como atualizo o servidor", "update"),
    ("bot em loop", "loop"),
)


@pytest.fixture(scope="module")
def index(kb_text: str, tmp_path_factory):
    old = nexus_kb.KB_PATH
    nexus_kb.KB_PATH = KB
    idx = nexus_kb._KBIndex()
    yield idx
    nexus_kb.KB_PATH = old


@pytest.mark.parametrize("query,expected", RANKING)
def test_key_questions_retrieve_the_right_section(index, query: str, expected: str) -> None:
    results = index.search(query, 3)
    headers = [r.get("header", "").lower() for r in results]
    assert any(expected in h for h in headers), f"{query!r} -> {headers}"
