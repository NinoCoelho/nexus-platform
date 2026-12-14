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

from .. import secrets

CAPABILITIES_ENV = "NEXUS_PLATFORM_CAPABILITIES"
CAPABILITY_REASONS_ENV = "NEXUS_PLATFORM_CAPABILITY_REASONS"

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


@dataclass(frozen=True)
class Availability:
    """Whether a skill can run here, and the gap to report when it cannot."""

    available: bool = True
    kind: str | None = None  # "capability" | "credential"
    subject: str | None = None  # capability slug or credential name
    reason: str | None = None  # sentence the agent can relay to the user


def available_capabilities() -> frozenset[str] | None:
    """Capabilities the host declared, or ``None`` when it declared nothing."""
    raw = os.environ.get(CAPABILITIES_ENV)
    if raw is None:
        return None
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def capability_reasons() -> dict[str, str]:
    """Host-authored reasons per unavailable capability (malformed → empty)."""
    raw = os.environ.get(CAPABILITY_REASONS_ENV) or ""
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): str(value) for key, value in data.items() if value}


def capability_reason(capability: str) -> str:
    return capability_reasons().get(capability) or _DEFAULT_CAPABILITY_REASON.format(
        capability=capability
    )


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


def check(requires: Iterable[str] = (), credentials: Iterable[str] = ()) -> Availability:
    """Evaluate a skill's requirements against the current spawn's state."""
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
    for credential in credentials:
        if not credential_resolved(credential):
            return Availability(
                available=False,
                kind="credential",
                subject=credential,
                reason=_CREDENTIAL_REASON.format(credential=credential),
            )
    return Availability()
