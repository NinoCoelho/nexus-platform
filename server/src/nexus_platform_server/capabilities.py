# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""§14.1 — capability tags: the decision of which capabilities a worker may offer.

The satellite is a plan permission (``can_satellite``) executed by a bridge
(``bridge_tools``) and conditioned on the real presence of the device (relay). Only the
gateway knows these three facts — the core never probes the satellite; it reads what
this module decides at spawn and rewrites when the relay reports.

Live state: a spawn env never changes in a running process, so the decision
is also persisted in ``capability-state.json`` in the worker home
(:func:`write_capability_state`). The supervisor rewrites the file when a
satellite connects/disconnects (RelayHub hook) and the worker re-mirrors lazily on
every catalog read — new availability applies on the next turn, without a
respawn.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# §14.1 — capability tags the worker's skill catalog understands. The satellite
# is a plan permission (`can_satellite`); a skill tagged `requires: satellite`
# enters the catalog but does not run until this says otherwise.
SATELLITE_CAPABILITY = "satellite"

# §14.1 (live) — a spawn-scoped env cannot change while the worker runs, so the
# capability decision is also persisted here and re-read lazily by the worker
# (``availability.capability_state``). The supervisor rewrites it whenever the
# relay says a device connected or disconnected, so a satellite that connects
# mid-session flips the skill to available on the next turn — no respawn.
CAPABILITY_STATE_FILE = "capability-state.json"


# Tools that only the satellite executes (the server has no equivalent). `terminal_job`
# also runs in the server sandbox (plan with jobs) — see bridge_tools_for_plan.
SATELLITE_ONLY_TOOLS = frozenset(
    {"filesystem", "net_check", "sys_check", "desktop_observe", "desktop_act"}
)
# See/control the user's computer screen: opt-in per group (`can_desktop`), in addition to `can_satellite`.
DESKTOP_TOOLS = frozenset({"desktop_observe", "desktop_act"})
SATELLITE_TOOLS_HINT = "terminal, terminal_job, filesystem, browser, net_check, sys_check"

_BOT_COLOR_RE = __import__("re").compile(r"^#[0-9a-fA-F]{6}$")


def sanitize_bot(raw: object) -> dict[str, str] | None:
    """Bot identity (``{id, name, color}``) coming from the worker, bounded and control-free.

    Becomes the desktop cursor on the satellite: short name, color only ``#rrggbb``; anything else is
    discarded so that nothing the model/worker sends becomes markup or long text on screen.
    """
    if not isinstance(raw, dict):
        return None

    def clean(v: object, n: int) -> str:
        return "".join(ch for ch in str(v or "") if ch.isprintable())[:n].strip()

    bot_id = clean(raw.get("id"), 64)
    if not bot_id:
        return None
    color = clean(raw.get("color"), 7)
    return {
        "id": bot_id,
        "name": clean(raw.get("name"), 24) or "Bot",
        "color": color if _BOT_COLOR_RE.match(color) else "",
    }



def bridge_tools_for_plan(
    tools: list[str] | tuple[str, ...],
    plan: dict[str, Any] | None,
    *,
    sandbox_jobs: bool,
) -> list[str]:
    """`bridge_tools` that this user's worker may expose (stubs).

    A plan with ``can_satellite: false`` loses the satellite-exclusive tools
    (`filesystem`) and `terminal_job` — the latter only survives if the server sandbox
    offers it (``sandbox_jobs``). The gateway refuses anyway on every
    call; here the agent does not even see the tool (and the catalog says why).
    """
    if plan_flags(plan).get("can_satellite") is not False:
        if flag_allowed(plan, "can_desktop"):
            return list(tools)
        return [t for t in tools if t not in DESKTOP_TOOLS]
    return [
        t for t in tools
        if t not in SATELLITE_ONLY_TOOLS and (t != "terminal_job" or sandbox_jobs)
    ]


def plan_flags(plan: dict[str, Any] | None) -> dict[str, Any]:
    """Decode ``plans.flags_json`` (absent/malformed → empty flags)."""
    raw = plan.get("flags_json") if plan else None
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


# Group "Features" permissions: default when the flag is absent from the group.
# Voice/extension/iOS stay enabled (does not break existing groups); YOLO is
# an admin opt-in because it is the riskiest feature.
FEATURE_DEFAULTS: dict[str, bool] = {
    "can_voice": True,
    "can_extension": True,
    "can_ios": True,
    "can_yolo_session": False,
    "can_yolo_jobs": False,
    # Workflows are opt-in per group (they run tools unsupervised).
    "can_workflows": False,
    # Desktop control (screenshot + mouse/keyboard on the satellite): opt-in per group.
    "can_desktop": False,
    # Publishable dashboards (snapshot on the gateway, public/restricted link): opt-in per group.
    "can_dashboards": False,
    # Personal MCP servers (Settings > MCP: stdio runs arbitrary commands): admin-only
    # by default — admins define org-wide servers under Admin > Connections instead.
    "can_personal_mcp": False,
    # Microsoft 365 (mail, calendar, SharePoint as the user): opt-in per group.
    "can_m365": False,
    # Google (Gmail, Calendar, Drive, Sheets as the user): opt-in per group.
    "can_google": False,
}


def flag_allowed(plan: dict[str, Any] | None, key: str) -> bool:
    """O grupo permite ``key``? Ausente → :data:`FEATURE_DEFAULTS`."""
    value = plan_flags(plan).get(key)
    if isinstance(value, bool):
        return value
    return FEATURE_DEFAULTS.get(key, True)


def feature_snapshot(plan: dict[str, Any] | None) -> dict[str, bool]:
    return {key: flag_allowed(plan, key) for key in FEATURE_DEFAULTS}


GLOBAL_VOICE_KEY = "voice"
GLOBAL_SEARCH_KEY = "search"
GLOBAL_AGENT_KEY = "agent"
GLOBAL_BRANDING_KEY = "branding"
GLOBAL_KEYS = (GLOBAL_VOICE_KEY, GLOBAL_SEARCH_KEY, GLOBAL_AGENT_KEY, GLOBAL_BRANDING_KEY)


def capability_env(
    plan: dict[str, Any] | None,
    *,
    satellite_connected: bool,
    bridge_enabled: bool,
) -> dict[str, str]:
    """Env vars that tell the worker which capabilities exist (and why not).

    Always sets ``NEXUS_PLATFORM_CAPABILITIES``, so an empty value unambiguously
    means "none" — never "host did not say" (which the core reads as standalone
    local tools). Reasons are host-authored: they are sentences the agent can
    relay to the user, per §14.1.
    """
    if plan_flags(plan).get("can_satellite") is False:
        reason = (
            f"needs the satellite app ({SATELLITE_TOOLS_HINT} on the user's own computer), "
            "which is not enabled on this plan — ask your admin"
        )
    elif not bridge_enabled:
        reason = (
            f"needs the satellite app ({SATELLITE_TOOLS_HINT}) — "
            "local tool execution is disabled on this server"
        )
    elif not satellite_connected:
        reason = (
            f"needs the satellite app ({SATELLITE_TOOLS_HINT}) — "
            "no computer of yours is connected yet. "
            "Offer to connect one instead of retrying the work here."
        )
    else:
        return {"NEXUS_PLATFORM_CAPABILITIES": SATELLITE_CAPABILITY}
    return {
        "NEXUS_PLATFORM_CAPABILITIES": "",
        "NEXUS_PLATFORM_CAPABILITY_REASONS": json.dumps(
            {SATELLITE_CAPABILITY: reason}, ensure_ascii=False
        ),
    }


def capability_state_path(user_home: str | Path) -> Path:
    """Where the live capability state lives inside a worker's home."""
    return Path(user_home) / ".nexus-platform" / CAPABILITY_STATE_FILE


def write_capability_state(
    path: Path,
    env: dict[str, str],
    disabled_skills: list[str] | tuple[str, ...] = (),
    extra: dict[str, Any] | None = None,
) -> Path:
    """Persist the spawn-decision capability env as JSON the worker re-reads.

    ``disabled_skills`` ride the same file (§14.1 user overrides): one atomic
    rewrite carries both live facts to the worker. Failure is logged by the
    caller — a stale file degrades to the spawn env, which is the same answer
    it gave before (§14.1 keeps working).
    """
    payload = {
        "capabilities": [
            part.strip()
            for part in (env.get("NEXUS_PLATFORM_CAPABILITIES") or "").split(",")
            if part.strip()
        ],
        "reasons": json.loads(env.get("NEXUS_PLATFORM_CAPABILITY_REASONS") or "{}"),
        "disabled_skills": sorted(disabled_skills),
    }
    if extra:
        # `features` (group permissions) and `global` (admin config) — read
        # by the core in platform_core.host_policy.
        payload.update(extra)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path
