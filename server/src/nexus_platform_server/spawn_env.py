# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Worker spawn env — everything the user's process sees at birth.

A single place for the env contract (the supervisor only consumes it): headless
nexus base, platform seam (bridge/skills), §14.1 capabilities (+ live
state) and §7.1 service credentials. Credential values exist only
in this in-memory dict and in the worker process — never in a client API,
prompt or transcript (invariant no. 15); revocation takes effect on the next spawn.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from platform_core.secrets import platform_env_name

from .backup.boot import schedulers_paused
from .capabilities import (
    bridge_tools_for_plan,
    capability_env,
    capability_state_path,
    write_capability_state,
)
from .seed_skills import bundled_skills_dir, platform_skills_dir

log = logging.getLogger(__name__)


def build_worker_env(
    config: Any,
    store: Any,
    user_id: str,
    user: dict[str, Any],
    *,
    uds_path: str,
    token: str,
    satellite_status: Callable[[str], bool] | None,
) -> dict[str, str]:
    """The complete env for a `nexus_platform_worker` process."""
    env = os.environ.copy()
    _apply_base(env, config, user_id, user, uds_path=uds_path, token=token)
    _apply_seams(env, config)
    env["NEXUS_PLATFORM_EVENT_QUEUE"] = "1"  # the gateway collects the workflow outbox and runs cron
    # An offboarded account's worker exists only for read-only handover: no heartbeat/calendar/
    # workflow triggers or dashboard republish may fire (the core skips them on this flag).
    if user.get("status") == "offboarded" or schedulers_paused(config.data_dir):
        env["NEXUS_PLATFORM_NO_SCHEDULERS"] = "1"
    else:
        env.pop("NEXUS_PLATFORM_NO_SCHEDULERS", None)
    # Phase 5: read-only tools kb_search/kb_read (they query the gateway, which
    # applies per-user grants/ACL — the worker never touches KB files).
    from .enterprise_store import kb_tools_wanted

    if kb_tools_wanted(config, store):
        env["NEXUS_PLATFORM_KB"] = "1"
    else:
        env.pop("NEXUS_PLATFORM_KB", None)
    # Microsoft 365 tools: visible only to groups with can_m365 (masters always). The real
    # check (connector on, user connected, flag) is the gateway's on every call.
    from .capabilities import flag_allowed

    if user.get("role") == "master" or flag_allowed(
        store.get_plan(str(user.get("plan_id") or "")), "can_m365"
    ):
        env["NEXUS_PLATFORM_M365"] = "1"
    else:
        env.pop("NEXUS_PLATFORM_M365", None)
    if user.get("role") == "master" or flag_allowed(
        store.get_plan(str(user.get("plan_id") or "")), "can_google"
    ):
        env["NEXUS_PLATFORM_GOOGLE"] = "1"
    else:
        env.pop("NEXUS_PLATFORM_GOOGLE", None)
    _apply_capabilities(env, config, store, user_id, user, satellite_status)
    _apply_credentials(env, config, store, user_id)
    _apply_connections(env, config, store, user_id)
    _apply_shared_mounts(env, config, store, user_id)
    _apply_shared_skills(env, store, user_id)
    _apply_model_caps(env, config, store, user)
    return env


def _apply_base(
    env: dict[str, str],
    config: Any,
    user_id: str,
    user: dict[str, Any],
    *,
    uds_path: str,
    token: str,
) -> None:
    env.update(
        {
            "HOME": str(user["home_path"]),
            "NEXUS_USER_ID": user_id,
            # Author stamp for card comments (worker is single-user; never used for auth).
            "NEXUS_USER_EMAIL": str(user.get("email") or ""),
            "NEXUS_USER_HOME": str(user["home_path"]),
            "NEXUS_INSTANCE_TOKEN": token,
            "NEXUS_GATEWAY_IPC": uds_path,
            "NEXUS_LLM_BASE_URL": f"{config.gateway_base_url}/internal/llm/v1",
            "NEXUS_LLM_API_KEY": token,
            # The worker NEVER pins the model: it sends "auto" and the gateway resolves
            # (models DB → heuristic router → default). Pinning the toml
            # default here bypassed the router — every worker call
            # was born with an explicit model and was billed without routing.
            "NEXUS_LLM_MODEL": "auto",
            "NEXUS_DISABLE_VAULT_WATCH": "1",
            "NEXUS_DISABLE_OCR": "1",
            "NEXUS_SKILLS_SKIP_VENV": "1",
            "NEXUS_HEADLESS_BOOT": "1",
            # Models (HF/fastembed/spaCy) are HOST resources — shared
            # cache, not re-downloaded per user (invariant no. 2
            # in spirit: infra in the control plane, not in the user's home)
            "HF_HOME": str(config.cache_dir / "huggingface"),
            "XDG_CACHE_HOME": str(config.cache_dir / "xdg"),
            "NEXUS_PLATFORM_IPC_DIR": str(config.ipc_dir),
            "NEXUS_PLATFORM_GATEWAY_URL": config.gateway_base_url,
            # Platform seam: user = master of their own worker
            # (unlocks bot_config/teams/session_dispatch — coordinator_tools)
            "NEXUS_PLATFORM_MASTER": "1",
        }
    )


def _apply_seams(env: dict[str, str], config: Any) -> None:
    if config.seed_skills:
        # Seed only the listed builtins — lean deployment (owner's
        # review); unset seeds all (local nexus default).
        env["NEXUS_SKILLS_SEED_ONLY"] = config.seed_skills
    if config.bridge_tools:
        # Local tools the worker exposes as PROXY STUBS (dispatched via the
        # bridge to the satellite). Empty = off (invariant no. 1).
        env["NEXUS_PLATFORM_BRIDGE_TOOLS"] = ",".join(config.bridge_tools)
    # Skills catalog with a single owner: the directory platform_core reads
    # (SKILLS_DIR, under the user's HOME) and the bundled source resolved BY THE
    # GATEWAY — BUG A (2026-12-13) showed the worker being born with 0 skills
    # when the core's default did not find the bundle. Explicit > implicit.
    # Inviolable rule: the state directory is always .nexus-platform — the
    # legacy path is forbidden (guard test core/test_home_dir_rule).
    user_home = env.get("NEXUS_USER_HOME", "")
    if user_home:
        env["NEXUS_SKILLS_DIR"] = str(platform_skills_dir(user_home))
    bundled = bundled_skills_dir()
    if bundled is not None:
        env["NEXUS_BUILTIN_SKILLS_DIR"] = str(bundled)


def capability_snapshot(
    config: Any,
    store: Any,
    user_id: str,
    user: dict[str, Any],
    satellite_status: Callable[[str], bool] | None,
) -> tuple[dict[str, str], list[str]]:
    """§14.1 + overrides: the capabilities env and the user's disabled skills.

    A single function for both consumers (spawn and live refresh) —
    they never diverge on what the worker should see.
    """
    plan = store.get_plan(str(user.get("plan_id") or ""))
    connected = bool(satellite_status and satellite_status(user_id))
    env = capability_env(plan, satellite_connected=connected, bridge_enabled=bool(config.bridge_tools))
    disabled = sorted(store.disabled_skills(user_id))
    if disabled:
        env["NEXUS_SKILLS_DISABLE"] = ",".join(disabled)
    else:
        env.pop("NEXUS_SKILLS_DISABLE", None)
    return env, disabled


def host_state(store: Any, user: dict[str, Any]) -> dict[str, Any]:
    """`features` + `global` sections of the live state (host policy)."""
    from .capabilities import feature_snapshot

    plan = store.get_plan(str(user.get("plan_id") or ""))
    out: dict[str, Any] = {"features": feature_snapshot(plan)}
    from .capabilities import GLOBAL_KEYS

    globals_: dict[str, Any] = {}
    for key in GLOBAL_KEYS:
        value = store.get_global_setting(key)
        if value:
            globals_[key] = value
    if globals_:
        out["global"] = globals_
    return out


def _apply_capabilities(
    env: dict[str, str],
    config: Any,
    store: Any,
    user_id: str,
    user: dict[str, Any],
    satellite_status: Callable[[str], bool] | None,
) -> None:
    """§14.1 — capability tags: the worker's catalog marks `requires:
    satellite` as unavailable when the plan does not allow it, the bridge is
    off or none of the user's satellites is connected (the agent responds
    gracefully instead of hitting "tool not found")."""
    cap_env, disabled = capability_snapshot(config, store, user_id, user, satellite_status)
    env.update(cap_env)
    # `socket` tool: the worker only registers the stub if the group grants it (visibility;
    # the real authorization is the gateway's on every call — docs/server-socket.md).
    from .socket_policy import socket_policy

    if socket_policy(store.get_plan(str(user.get("plan_id") or ""))) is not None:
        env["NEXUS_PLATFORM_SOCKET"] = "1"
    # `terminal_job`: the stub only exists if the group grants jobs (the real authorization
    # is the gateway's on every call — docs/server-terminal.md).
    from .terminal_sandbox import terminal_policy

    job_policy = terminal_policy(store.get_plan(str(user.get("plan_id") or "")))
    sandbox_jobs = bool(job_policy is not None and job_policy.max_jobs > 0 and config.terminal_enabled)
    if sandbox_jobs:
        env["NEXUS_PLATFORM_TERMINAL_JOBS"] = "1"
    else:
        env.pop("NEXUS_PLATFORM_TERMINAL_JOBS", None)
    # Satellite stubs (`filesystem`, `terminal_job`) only for those the plan allows.
    if config.bridge_tools:
        allowed = bridge_tools_for_plan(
            config.bridge_tools,
            store.get_plan(str(user.get("plan_id") or "")),
            sandbox_jobs=sandbox_jobs,
        )
        if allowed:
            env["NEXUS_PLATFORM_BRIDGE_TOOLS"] = ",".join(allowed)
        else:
            env["NEXUS_PLATFORM_BRIDGE_TOOLS"] = ""
    state_path = capability_state_path(user["home_path"])
    try:
        write_capability_state(
            state_path, env, disabled_skills=disabled, extra=host_state(store, user)
        )
    except Exception:  # live state is an optimization — the spawn env suffices
        log.exception("capabilities: failed to write the live state (user %s)", user_id)
    env["NEXUS_PLATFORM_CAPABILITY_STATE"] = str(state_path)


def entitled_credential_values(config: Any, store: Any, user_id: str) -> dict[str, str]:
    """§7.1 — the user's ENTITLED SET (private ∪ org granted to them/plan ∪
    org granted to skills) already decrypted, indexed by env name
    (``NEXUS_PLATFORM_CRED_<NAME>``). Single source for spawn and live push."""
    user_row = store.get_user(user_id)
    if user_row is None:
        return {}
    # same secret as auth (jwt_secret in data_dir) — the Fernet key of
    # credentials derives from it, same on the gateway.
    from .security import fernet_for

    secret = (Path(config.data_dir) / "jwt_secret").read_text(encoding="utf-8").strip()
    f = fernet_for(secret)
    out: dict[str, str] = {}
    for cred in store.resolve_credentials_for_user(user_row):
        # name → env var is a single contract in the core (`env_key`), the same one
        # the skills' `$NAME` resolves to in the worker. Store order: the user's OWN
        # comes last and wins over the corporate one with the same name.
        env_name = platform_env_name(str(cred["name"]))
        out[env_name] = f.decrypt(cred["value_enc"].encode("utf-8")).decode("utf-8")
    return out


def _apply_credentials(env: dict[str, str], config: Any, store: Any, user_id: str) -> None:
    """Inject into the spawn env, memory-only, by NAME."""
    try:
        env.update(entitled_credential_values(config, store, user_id))
    except Exception:
        log.exception("credentials: spawn injection failed (user %s)", user_id)


def effective_context_window(entry: Any) -> int:
    """Window the worker should use for a gateway model: the one registered
    in Admin or, if empty, the one the core knows for the upstream model (e.g.
    glm-5.x → 200K). Without this the worker fell back to 32K, because it asks for
    "auto"/"strategy:*", names the core's table does not recognize. 0 = unknown."""
    if getattr(entry, "context_window", 0) > 0:
        return int(entry.context_window)
    from platform_core.agent.loop.overflow import known_context_window

    return known_context_window(str(getattr(entry, "upstream_model", "") or ""))


def _apply_model_caps(env: dict[str, str], config: Any, store: Any, user: dict[str, Any]) -> None:
    """Capabilities of the models the user's group may use, computed at
    spawn: NEXUS_LLM_CONTEXT_WINDOW = SMALLEST known window (the router may
    land on any; NULL ignored — with none known it is not set, the
    core assumes 32K) and NEXUS_LLM_TAGS=vision if any model has vision."""
    from types import SimpleNamespace

    from .llm_proxy import _entry_from_row, model_allowed

    # Inherited from the gateway env must not leak to the worker.
    env.pop("NEXUS_LLM_CONTEXT_WINDOW", None)
    env.pop("NEXUS_LLM_TAGS", None)
    env.pop("NEXUS_LLM_VISION_MODELS", None)
    try:
        plan = store.get_plan(str(user.get("plan_id") or ""))
        ns = SimpleNamespace(store=store, config=config)
        windows: list[int] = []
        vision = False
        vision_names: list[str] = []
        for row in store.list_models(enabled_only=True):
            entry = _entry_from_row(ns, row)
            if entry is None or not model_allowed(plan, entry.name):
                continue
            window = effective_context_window(entry)
            if window > 0:
                windows.append(window)
            vision = vision or entry.vision
            if entry.vision:
                vision_names.append(entry.name)
        if windows:
            env["NEXUS_LLM_CONTEXT_WINDOW"] = str(min(windows))
        if vision:
            env["NEXUS_LLM_TAGS"] = "vision"
        # Which models (by gateway name) see images: desktop control only runs on them.
        env["NEXUS_LLM_VISION_MODELS"] = json.dumps(vision_names)
    except Exception:
        log.exception("model capabilities: spawn failure")


CONNECTIONS_ENV = "NEXUS_PLATFORM_CONNECTIONS"


def entitled_connection_overlay(config: Any, store: Any, user_id: str) -> dict[str, dict[str, Any]]:
    """Admin-defined connections the user's group may use, secrets decrypted.

    Single source for spawn (env) and live push (``PUT /internal/connections``).
    """
    user_row = store.get_user(user_id)
    if user_row is None:
        return {}
    from . import connections as C
    from .security import fernet_for

    secret = (Path(config.data_dir) / "jwt_secret").read_text(encoding="utf-8").strip()
    return C.build_overlay(store.resolve_connections_for_user(user_row), fernet_for(secret))


def _apply_connections(env: dict[str, str], config: Any, store: Any, user_id: str) -> None:
    """Memory-only, like credentials: the first MCP start already sees the overlay."""
    try:
        overlay = entitled_connection_overlay(config, store, user_id)
        if overlay:
            env[CONNECTIONS_ENV] = json.dumps(overlay)
        else:
            env.pop(CONNECTIONS_ENV, None)
    except Exception:
        log.exception("connections: spawn injection failed (user %s)", user_id)


def _apply_shared_mounts(env: dict[str, str], config: Any, store: Any, user_id: str) -> None:
    """Shared folders the user may reach (memory-only overlay; the gateway owns the ACL)."""
    from . import shared_folders as SF

    try:
        user = store.get_user(user_id)
        overlay = SF.mount_overlay(config.data_dir, store, user) if user else {}
        if overlay:
            env[SF.MOUNTS_ENV] = json.dumps(overlay)
        else:
            env.pop(SF.MOUNTS_ENV, None)
    except Exception:
        log.exception("shared folders: spawn injection failed (user %s)", user_id)


def _apply_shared_skills(env: dict[str, str], store: Any, user_id: str) -> None:
    """Skills other users shared with this user, by reference (memory-only, no clone)."""
    from . import shared_skills as SS

    try:
        user = store.get_user(user_id)
        overlay = SS.source_overlay(store, user) if user else {}
        if overlay:
            env[SS.SKILLS_ENV] = json.dumps(overlay)
        else:
            env.pop(SS.SKILLS_ENV, None)
    except Exception:
        log.exception("shared skills: spawn injection failed (user %s)", user_id)
