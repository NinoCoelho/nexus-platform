# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skill model for Nexus."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict


class KeyRequirement(BaseModel):
    """A credential a skill needs to function.

    Drives the first-use prompt: when the agent runs ``skill_view`` and a
    declared key is neither in the env nor in ``~/.nexus-platform/secrets.toml``,
    the user is prompted via a masked HITL form. ``help`` and ``url``
    customize the prompt copy and the "Get it here →" link.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    help: str | None = None
    url: str | None = None


class DerivedFromSource(BaseModel):
    """A single upstream source consulted while building a derived skill."""

    model_config = ConfigDict(frozen=True)

    slug: str = ""
    url: str = ""
    title: str = ""


class DerivedFrom(BaseModel):
    """Provenance of a skill built by the capability wizard.

    Captures the user's plain-language ask plus the upstream sources the
    agent reviewed when synthesizing the SKILL.md. Surfaced in the UI as
    "Built from your request: '…'" so the lineage stays visible without
    putting GitHub URLs front-and-center.
    """

    model_config = ConfigDict(frozen=True)

    wizard_ask: str = ""
    wizard_built_at: str = ""
    sources: tuple[DerivedFromSource, ...] = ()


class SharedFolderNeed(BaseModel):
    """A shared folder a skill reads/writes (frontmatter ``shared_folders``)."""

    model_config = ConfigDict(frozen=True)

    name: str
    role: Literal["reader", "editor", "manager"] = "editor"


class Skill(BaseModel):
    """A single skill loaded from disk."""

    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    body: str
    source_dir: Path
    trust: Literal["builtin", "user", "agent", "shared"] = "user"
    requires_keys: tuple[KeyRequirement, ...] = ()
    # §14.1 — capabilities the host must offer for the skill to run
    # (e.g. ``satellite``). Catalog marks it unavailable when the host says so.
    requires: tuple[str, ...] = ()
    # Where the skill's machine work may run: ``any`` (machine-independent — the
    # gateway may use the server sandbox without asking), ``server`` (same, and
    # never needs the user's computer) or ``device`` (needs the user's machine).
    runs_on: Literal["any", "server", "device"] = "device"
    # §7.1 — service credentials the skill uses, referenced by NAME. The value
    # is resolved server-side; the body only carries ``$NAME`` placeholders.
    credentials: tuple[str, ...] = ()
    # Tools the skill drives (``browser``, ``terminal``…). Measured against the
    # tools this deployment actually bridges, so a partial bridge never
    # advertises a skill that would fail with "tool not found".
    tools: tuple[str, ...] = ()
    derived_from: DerivedFrom | None = None
    python_version: str | None = None
    has_requirements: bool = False
    # Shared folders the skill needs (the share flow checks every grantee can reach them).
    shared_folders: tuple[SharedFolderNeed, ...] = ()
    # True: if a needed shared folder is not accessible the skill may use the user's own copy.
    personal_fallback: bool = False
    # Owner's e-mail when loaded by reference from another user (trust == "shared").
    shared_from: str | None = None
