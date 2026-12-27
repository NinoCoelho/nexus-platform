# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The standalone Mac app must not be told about a server sandbox it does not have."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from platform_core.agent import prompt_builder
from platform_core.skills.registry import SkillRegistry


def _prompt(tmp_path, profile="full"):
    return prompt_builder.build_system_prompt(SkillRegistry(tmp_path), profile=profile)


def test_server_prompt_uses_the_identity_untouched(tmp_path, monkeypatch):
    monkeypatch.delenv("NEXUS_PLATFORM_EDITION", raising=False)
    prompt = _prompt(tmp_path)
    assert prompt.startswith(prompt_builder.IDENTITY.strip())
    # the texts to swap still exist, word for word
    assert prompt_builder._WHERE_SERVER in prompt and prompt_builder._FILES_SERVER in prompt


@pytest.mark.parametrize("profile", ["full", "compact", "minimal"])
def test_standalone_prompt_is_local(tmp_path, monkeypatch, profile):
    monkeypatch.setenv("NEXUS_PLATFORM_EDITION", "standalone")
    prompt = _prompt(tmp_path, profile)
    assert "on the user's own Mac" in prompt and str(prompt_builder.vault_root()) in prompt
    for gone in ("workspace_transfer", "server sandbox", "sandbox cannot see"):
        assert gone not in prompt


@pytest.mark.parametrize("edition,sandboxed", [("", True), ("standalone", False)])
def test_tools_match_the_edition(tmp_path, edition, sandboxed):
    # descriptions are chosen at import: a fresh process, as in production
    code = """
import json
from loom.tools.registry import ToolRegistry
from platform_core.agent._loom_bridge import registry as r
from platform_core.tools import http_call, vault_tool
reg = ToolRegistry()
r._register_acp_and_workspace_tools(reg, None)
specs = [v for m in (http_call, vault_tool) for v in vars(m).values() if type(v).__name__ == "ToolSpec"]
print(json.dumps([reg.has("workspace_transfer"), any("sandboxed" in s.description for s in specs)]))
"""
    env = {**os.environ, "NEXUS_PLATFORM_EDITION": edition, "HOME": str(tmp_path)}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    assert json.loads(out.stdout.splitlines()[-1]) == [sandboxed, sandboxed]
