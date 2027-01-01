# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Worker entrypoint — spawned by the supervisor with a redirected HOME.

Boots the FULL core app (`platform_core.main.app`, full reuse of the loop)
listening on UDS (`NEXUS_GATEWAY_IPC`) — never a TCP port. The provider is the
gateway's LLM proxy via legacy env (NEXUS_LLM_BASE_URL/API_KEY/MODEL which the
supervisor injects with the ephemeral instance token).

Invariant no. 1: the local tools (terminal/filesystem/CDP/delegate) do NOT
exist in this process — patch in build_tool_registry BEFORE importing
nexus (security by physical absence, not by permission).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)


def _fail(msg: str) -> int:
    print(f"worker: {msg}", file=sys.stderr)
    return 2


def main() -> int:
    user_id = os.environ.get("NEXUS_USER_ID")
    user_home = os.environ.get("NEXUS_USER_HOME")
    uds = os.environ.get("NEXUS_GATEWAY_IPC")
    token = os.environ.get("NEXUS_INSTANCE_TOKEN")
    if not (user_id and user_home and uds and token):
        return _fail(
            "NEXUS_USER_ID, NEXUS_USER_HOME, NEXUS_GATEWAY_IPC and NEXUS_INSTANCE_TOKEN"
            " must be set by the supervisor"
        )
    # No `uv pip install` at worker boot (network hang in skill seeding;
    # skill venvs are left for the explicit invoke). nexus seam:
    # NEXUS_SKILLS_SKIP_VENV=1.
    os.environ.setdefault("NEXUS_SKILLS_SKIP_VENV", "1")

    # --- invariant no. 1: physical absence of local tools -------------
    from nexus_platform_worker.local_tools import (
        register_desktop_tools,
        register_filesystem_tool,
        register_list_devices_tool,
        register_net_check_tool,
        register_sys_check_tool,
        register_socket_tool,
        register_terminal_job_tool,
        strip_machine_tools,
    )

    import platform_core.agent._loom_bridge as _bridge

    _orig = _bridge.build_tool_registry
    built: list[list[str]] = []
    bridged: list[str] = []

    bridge_tools = {
        t.strip() for t in os.environ.get("NEXUS_PLATFORM_BRIDGE_TOOLS", "").split(",") if t.strip()
    }
    gateway_url = os.environ.get("NEXUS_PLATFORM_GATEWAY_URL", "").rstrip("/")
    instance_token = token

    if gateway_url:
        from nexus_platform_worker.shared_tools import install_assignment_hook, install_notice_sender

        install_assignment_hook(gateway_url, instance_token)
        install_notice_sender(gateway_url, instance_token)

        from platform_core.workflows import python_stage

        from nexus_platform_worker.python_runner import make_python_runner

        python_stage.set_runner(make_python_runner(gateway_url, instance_token))

    def _without_local_tools(*args, **kwargs):
        registry = _orig(*args, **kwargs)
        try:
            _, bridged_names = strip_machine_tools(
                registry,
                bridge_tools=bridge_tools,
                gateway_url=gateway_url,
                instance_token=instance_token,
            )
            bridged.extend(bridged_names)
            if os.environ.get("NEXUS_PLATFORM_SOCKET") == "1" and register_socket_tool(
                registry, gateway_url=gateway_url, instance_token=instance_token
            ):
                bridged.append("socket")
            if os.environ.get("NEXUS_PLATFORM_KB") == "1":
                from nexus_platform_worker.kb_tools import register_kb_tools

                if register_kb_tools(
                    registry, gateway_url=gateway_url, instance_token=instance_token
                ):
                    bridged.append("kb")
            if os.environ.get("NEXUS_PLATFORM_M365") == "1":
                from nexus_platform_worker.m365_tools import register_m365_tools

                if register_m365_tools(
                    registry, gateway_url=gateway_url, instance_token=instance_token
                ):
                    bridged.append("m365")
            if os.environ.get("NEXUS_PLATFORM_GOOGLE") == "1":
                from nexus_platform_worker.google_tools import register_google_tools

                if register_google_tools(
                    registry, gateway_url=gateway_url, instance_token=instance_token
                ):
                    bridged.append("google")
            from nexus_platform_worker.shared_tools import register_shared_tools

            if register_shared_tools(registry, gateway_url=gateway_url, instance_token=instance_token):
                bridged.append("shared_folder")
            # `terminal_job`: satellite (bridge_tools) or server sandbox (group with jobs).
            # The gateway decides the destination on every call (satellite wins).
            if (
                "terminal_job" in bridge_tools
                or os.environ.get("NEXUS_PLATFORM_TERMINAL_JOBS") == "1"
            ) and register_terminal_job_tool(
                registry, gateway_url=gateway_url, instance_token=instance_token
            ):
                bridged.append("terminal_job")
            if "net_check" in bridge_tools and register_net_check_tool(
                registry, gateway_url=gateway_url, instance_token=instance_token
            ):
                bridged.append("net_check")
            if "sys_check" in bridge_tools and register_sys_check_tool(
                registry, gateway_url=gateway_url, instance_token=instance_token
            ):
                bridged.append("sys_check")
            if bridge_tools & {"desktop_observe", "desktop_act"}:
                bridged.extend(
                    register_desktop_tools(
                        registry,
                        gateway_url=gateway_url,
                        instance_token=instance_token,
                    )
                )
            if bridge_tools & {"terminal", "filesystem", "browser", "net_check", "sys_check", "desktop_observe", "desktop_act"} and register_list_devices_tool(
                registry, gateway_url=gateway_url, instance_token=instance_token
            ):
                bridged.append("list_devices")
            if "filesystem" in bridge_tools and register_filesystem_tool(
                registry, gateway_url=gateway_url, instance_token=instance_token
            ):
                bridged.append("filesystem")
        except RuntimeError:
            # Fail-closed: a registry with a machine tool must not serve
            # turns. Aborting the boot is the correct behavior.
            raise
        except Exception:
            log.exception("worker: failed to remove machine tools — aborting")
            raise
        try:
            # Registered handlers, not `specs()` (filtered by discovery).
            built.append(sorted(registry.list_handlers()))
        except Exception:
            pass
        return registry

    _bridge.build_tool_registry = _without_local_tools

    # --- boot of the platform app (own core, .nexus-platform root) ------
    # Motor swapped at parity (plan §5.6/§14 block A): platform_core.main
    # replaces nexus.main as the worker entrypoint.
    from platform_core.main import app as nexus_app

    ipc_dir_env = os.environ.get("NEXUS_PLATFORM_IPC_DIR")
    ipc_dir = Path(ipc_dir_env) if ipc_dir_env else Path(uds).parent

    def _write_diagnostics() -> None:
        """Snapshot of the tools actually registered (smoke proof)."""
        try:
            for _ in range(240):
                if built:
                    break
                time.sleep(0.5)
            tools = sorted({name for names in built for name in names})
            path = ipc_dir.joinpath(f"{user_id}.registry.json")
            path.write_text(
                json.dumps(
                    {"user_id": user_id, "tools": tools, "bridged": sorted(set(bridged))}
                ),
                encoding="utf-8",
            )
            print(f"worker: registry diagnostics written to {path}", file=sys.stderr, flush=True)
        except Exception:
            import traceback

            print(
                "worker: registry diagnostics FAILED:\n" + traceback.format_exc(),
                file=sys.stderr,
                flush=True,
            )

    threading.Thread(target=_write_diagnostics, daemon=True).start()

    def _chmod_socket() -> None:
        """Production (distinct UIDs): socket accessible to the gateway's group."""
        sock = Path(uds)
        for _ in range(240):
            if sock.exists():
                try:
                    sock.chmod(0o660)
                except OSError:
                    pass
                return
            time.sleep(0.5)

    threading.Thread(target=_chmod_socket, daemon=True).start()

    from nexus_platform_worker.live_credentials import register as _register_live_credentials

    _register_live_credentials(nexus_app)

    from nexus_platform_worker.live_connections import register as _register_live_connections

    _register_live_connections(nexus_app)

    from nexus_platform_worker.live_shared_mounts import register as _register_live_shared_mounts

    _register_live_shared_mounts(nexus_app)

    if gateway_url:
        from nexus_platform_worker.push_events import register as _register_push_events

        _register_push_events(nexus_app, gateway_url=gateway_url, instance_token=instance_token)

    import uvicorn

    # graceful-shutdown timeout: an SSE stuck without a timeout held the graceful
    # shutdown forever — an orphan worker survived the gateway's reaper
    # (half of the fix; the other half is the SIGKILL in orphans.py).
    uvicorn.run(
        nexus_app,
        uds=uds,
        log_level="warning",
        access_log=False,
        timeout_graceful_shutdown=10,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
