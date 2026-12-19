# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""§14.1 — capability tags: a decisão de que capabilities um worker pode oferecer.

O satélite é uma permissão de plano (``can_satellite``) executada por bridge
(``bridge_tools``) e condicionada à presença real do dispositivo (relay). Só o
gateway sabe esses três fatos — o core nunca sonda o satélite; ele lê o que
este módulo decide no spawn e reescreve quando o relay avisa.

Estado vivo: um env de spawn nunca muda em processo rodando, então a decisão
também é persistida em ``capability-state.json`` no home do worker
(:func:`write_capability_state`). O supervisor reescreve o arquivo quando um
satélite conecta/desconecta (hook do RelayHub) e o worker re-espelha lazy a
cada leitura do catálogo — disponibilidade nova vale no próximo turno, sem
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


# Tools que só o satélite executa (o servidor não tem equivalente). `terminal_job`
# também roda no sandbox do servidor (plano com jobs) — ver bridge_tools_for_plan.
SATELLITE_ONLY_TOOLS = frozenset(
    {"filesystem", "net_check", "sys_check", "desktop_observe", "desktop_act"}
)
# Ver/controlar a tela do computador do usuário: opt-in por grupo (`can_desktop`), além de `can_satellite`.
DESKTOP_TOOLS = frozenset({"desktop_observe", "desktop_act"})
SATELLITE_TOOLS_HINT = "terminal, terminal_job, filesystem, browser, net_check, sys_check"

_BOT_COLOR_RE = __import__("re").compile(r"^#[0-9a-fA-F]{6}$")


def sanitize_bot(raw: object) -> dict[str, str] | None:
    """Identidade do bot (``{id, name, color}``) vinda do worker, limitada e sem controles.

    Vira o cursor do desktop no satélite: nome curto, cor só ``#rrggbb``; qualquer outra coisa é
    descartada para nada do que o modelo/worker mande virar markup ou texto longo na tela.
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
    """`bridge_tools` que o worker deste usuário pode expor (stubs).

    Plano com ``can_satellite: false`` perde as tools exclusivas do satélite
    (`filesystem`) e `terminal_job` — esta só sobrevive se o sandbox do servidor
    a oferece (``sandbox_jobs``). O gateway recusa de qualquer modo a cada
    chamada; aqui o agente nem vê a tool (e o catálogo diz por quê).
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


# Permissões de grupo "Recursos": default quando a flag está ausente no grupo.
# Voz/extensão/iOS seguem liberados (não quebra grupos existentes); YOLO é
# opt-in do admin por ser o recurso mais arriscado.
FEATURE_DEFAULTS: dict[str, bool] = {
    "can_voice": True,
    "can_extension": True,
    "can_ios": True,
    "can_yolo_session": False,
    "can_yolo_jobs": False,
    # Workflows são opt-in por grupo (executam tools sem supervisão).
    "can_workflows": False,
    # Controle do desktop (screenshot + mouse/teclado no satélite): opt-in por grupo.
    "can_desktop": False,
    # Dashboards publicáveis (snapshot no gateway, link público/restrito): opt-in por grupo.
    "can_dashboards": False,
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
        # `features` (permissões do grupo) e `global` (config do admin) — lidos
        # pelo core em platform_core.host_policy.
        payload.update(extra)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path
