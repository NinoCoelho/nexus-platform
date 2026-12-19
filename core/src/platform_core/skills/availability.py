# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skill availability — capability tags (§14.1) and declared credentials (§7.1).

A skill declares what it needs in its frontmatter::

    requires: [satellite]        # capability the host must offer
    credentials: [jira-token]    # service credential, referenced BY NAME

A skill whose requirement is unmet stays in the catalog — the agent must know
*why* it cannot run so it can answer gracefully instead of calling a tool that
is not there. This module answers one question per skill (can it run here, and
if not, where is the gap) from spawn-time state only:

* ``NEXUS_PLATFORM_CAPABILITIES`` — comma list of capabilities available now.
  Absent means the host did not declare any, i.e. a standalone core where the
  local tools really exist; an explicit empty string means "none available".
* ``NEXUS_PLATFORM_CAPABILITY_REASONS`` — JSON ``{capability: reason}`` the
  host authors (the platform knows whether the satellite is entitled, installed
  or connected; the core does not probe).
* ``NEXUS_PLATFORM_CRED_<NAME>`` — the entitled credential set (§7.1).
* ``NEXUS_PLATFORM_CAPABILITY_STATE`` — path to a small JSON the supervisor
  rewrites whenever the satellite connects or disconnects. A spawn-scoped env
  can never change while the worker runs, so live state travels through this
  file: the worker re-reads it lazily (mtime+size cached) at each turn, which
  is why a satellite that connects mid-session flips the skill to available on
  the **next turn** instead of needing a respawn.
* ``NEXUS_PLATFORM_BRIDGE_TOOLS`` — the tool names this deployment exposes over
  the satellite bridge. A skill that declares ``tools:`` is measured against
  it, so a partial bridge (say, only ``terminal``) never advertises a skill
  that would fail with "tool not found".

Credential resolution is a boolean on purpose: the value stays in the env and
is only substituted at the tool boundary, so it never reaches the prompt,
the transcript, or a tool result (invariante nº 15).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .. import secrets

CAPABILITIES_ENV = "NEXUS_PLATFORM_CAPABILITIES"
CAPABILITY_REASONS_ENV = "NEXUS_PLATFORM_CAPABILITY_REASONS"
CAPABILITY_STATE_ENV = "NEXUS_PLATFORM_CAPABILITY_STATE"
BRIDGE_TOOLS_ENV = "NEXUS_PLATFORM_BRIDGE_TOOLS"
# §14.1 — PER-USER overrides: skills the user turned off. Injected at
# spawn and mirrored in the live state (same file as the capabilities); a skill
# turned off vanishes from the catalog (≠ [unavailable], which stays listed with a reason).
DISABLED_SKILLS_ENV = "NEXUS_SKILLS_DISABLE"

# Capability slugs are lowercase kebab (``satellite``, ``local-tools``…).
CAPABILITY_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
# Credential names follow the platform store's contract (§7.1).
CREDENTIAL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")

_DEFAULT_CAPABILITY_REASON = (
    "requires the `{capability}` capability, which is not available in this environment"
)
_CREDENTIAL_REASON = (
    "needs the credential `{credential}` — not configured. Tell the user they can "
    "add it in Settings → Credentials, or ask their admin if it is an organization "
    "credential. Do not run this skill's steps without it."
)
_TOOL_REASON = (
    "needs the `{tool}` tool, which this deployment does not run for you. Tell the "
    "user their admin can enable it; do not try the tool."
)


@dataclass(frozen=True)
class Availability:
    """Whether a skill can run here, and the gap to report when it cannot."""

    available: bool = True
    kind: str | None = None  # "capability" | "credential" | "tool"
    subject: str | None = None  # capability slug, credential name or tool name
    reason: str | None = None  # sentence the agent can relay to the user


@dataclass(frozen=True)
class _State:
    capabilities: frozenset[str] | None
    reasons: dict[str, str]
    disabled: frozenset[str]


# (path, mtime_ns, size) → parsed state. One worker process serves one user, so
# a module-global cache is safe; the key invalidates on the supervisor's rewrite.
_state_cache: tuple[str, int, int, _State] | None = None


def _parse_state(raw: str) -> _State | None:
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    caps = data.get("capabilities")
    if caps is None:
        capabilities = None
    elif isinstance(caps, list):
        capabilities = frozenset(str(c).strip() for c in caps if str(c).strip())
    else:
        return None
    raw_reasons = data.get("reasons")
    reasons = (
        {str(k): str(v) for k, v in raw_reasons.items() if v}
        if isinstance(raw_reasons, dict)
        else {}
    )
    raw_disabled = data.get("disabled_skills")
    disabled = (
        frozenset(str(d).strip() for d in raw_disabled if str(d).strip())
        if isinstance(raw_disabled, list)
        else frozenset()
    )
    return _State(capabilities=capabilities, reasons=reasons, disabled=disabled)


def _state_from_file(path: Path) -> _State | None:
    global _state_cache
    try:
        stat = path.stat()
    except OSError:
        _state_cache = None
        return None
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _state_cache is not None and _state_cache[:3] == key:
        return _state_cache[3]
    try:
        state = _parse_state(path.read_text(encoding="utf-8"))
    except OSError:
        state = None
    if state is not None:
        _state_cache = (*key, state)
    return state


def _state_from_env() -> _State:
    raw = os.environ.get(CAPABILITIES_ENV)
    capabilities = (
        None
        if raw is None
        else frozenset(part.strip() for part in raw.split(",") if part.strip())
    )
    reasons_raw = os.environ.get(CAPABILITY_REASONS_ENV) or ""
    reasons: dict[str, str] = {}
    if reasons_raw.strip():
        try:
            data = json.loads(reasons_raw)
        except (json.JSONDecodeError, TypeError):
            data = {}
        if isinstance(data, dict):
            reasons = {str(k): str(v) for k, v in data.items() if v}
    disabled_raw = os.environ.get(DISABLED_SKILLS_ENV) or ""
    disabled = frozenset(part.strip() for part in disabled_raw.split(",") if part.strip())
    return _State(capabilities=capabilities, reasons=reasons, disabled=disabled)


def capability_state() -> _State:
    """Live capability state: supervisor's state file wins, env is the fallback.

    The file only exists on the platform (the supervisor writes it and passes
    ``NEXUS_PLATFORM_CAPABILITY_STATE``); a standalone core keeps using the env
    contract, which is also what the tests exercise.
    """
    path_raw = os.environ.get(CAPABILITY_STATE_ENV)
    if path_raw:
        state = _state_from_file(Path(path_raw))
        if state is not None:
            return state
    return _state_from_env()


def available_capabilities() -> frozenset[str] | None:
    """Capabilities available now, or ``None`` when the host declared nothing."""
    return capability_state().capabilities


def capability_reasons() -> dict[str, str]:
    """Host-authored reasons per unavailable capability (malformed → empty)."""
    return capability_state().reasons


def capability_reason(capability: str) -> str:
    return capability_reasons().get(capability) or _DEFAULT_CAPABILITY_REASON.format(
        capability=capability
    )


def bridged_tools() -> frozenset[str] | None:
    """Tools this deployment exposes over the bridge, or ``None`` (local core)."""
    raw = os.environ.get(BRIDGE_TOOLS_ENV)
    if raw is None:
        return None
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def disabled_skills() -> frozenset[str]:
    """Skills the user switched off (§14.1 overrides) — they leave the catalog."""
    return capability_state().disabled


def is_disabled(name: str) -> bool:
    return name in disabled_skills()


def credential_placeholder(name: str) -> str:
    """``$NAME`` placeholder a skill body uses for credential ``name``."""
    return "$" + secrets.env_key(name)


def credential_resolved(name: str) -> bool:
    """True when the credential is available by name (its value is never read).

    Checks the plain name and its upper-case env form: a user who typed the key
    in Settings → Credentials as ``JIRA_TOKEN`` satisfies a skill that declares
    ``jira-token``, and vice versa.
    """
    return bool(secrets.resolve(name) or secrets.resolve(secrets.env_key(name)))


def check(
    requires: Iterable[str] = (),
    credentials: Iterable[str] = (),
    tools: Iterable[str] = (),
) -> Availability:
    """Evaluate a skill's requirements against the current spawn's state.

    Order matters for the answer the user gets: capability first (a plan
    limitation is not the same as a missing tool), then the tools the
    deployment actually bridges, then credentials.
    """
    declared = available_capabilities()
    if declared is not None:
        for capability in requires:
            if capability not in declared:
                return Availability(
                    available=False,
                    kind="capability",
                    subject=capability,
                    reason=capability_reason(capability),
                )
    bridged = bridged_tools()
    if bridged is not None:
        for tool in tools:
            if tool not in bridged:
                return Availability(
                    available=False,
                    kind="tool",
                    subject=tool,
                    reason=_TOOL_REASON.format(tool=tool),
                )
    for credential in credentials:
        if not credential_resolved(credential):
            return Availability(
                available=False,
                kind="credential",
                subject=credential,
                reason=_CREDENTIAL_REASON.format(credential=credential),
            )
    return Availability()
