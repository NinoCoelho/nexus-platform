# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Entrypoint do worker — spawnado pelo supervisor com HOME redirecionado.

Boota o app nexus COMPLETO (`nexus.main.build_app`, reuso integral do loop)
escutando em UDS (`NEXUS_GATEWAY_IPC`) — nunca porta TCP. O provider é o
proxy LLM do gateway via env legacy (NEXUS_LLM_BASE_URL/API_KEY/MODEL que o
supervisor injeta com o token efêmero de instância).

Invariante nº 1: as tools locais (terminal/filesystem/CDP/delegate) NÃO
existem neste processo — patch no build_tool_registry ANTES do import do
nexus (segurança por ausência física, não por permissão).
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
            "NEXUS_USER_ID, NEXUS_USER_HOME, NEXUS_GATEWAY_IPC e NEXUS_INSTANCE_TOKEN"
            " devem ser definidos pelo supervisor"
        )
    # Sem `uv pip install` no boot do worker (network hang em seed de skills;
    # venvs de skill ficam para o invoke explícito). Seam do nexus:
    # NEXUS_SKILLS_SKIP_VENV=1.
    os.environ.setdefault("NEXUS_SKILLS_SKIP_VENV", "1")

    # --- invariante nº 1: ausência física das tools locais -------------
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
            # `terminal_job`: satélite (bridge_tools) ou sandbox do servidor (grupo com jobs).
            # O gateway decide o destino a cada chamada (satélite vence).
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
            # Fail-closed: um registry com tool de máquina não pode servir
            # turnos. Abortar o boot é o comportamento correto.
            raise
        except Exception:
            log.exception("worker: falha ao remover tools de máquina — abortando")
            raise
        try:
            # Handlers registrados, não `specs()` (filtrado pela descoberta).
            built.append(sorted(registry.list_handlers()))
        except Exception:
            pass
        return registry

    _bridge.build_tool_registry = _without_local_tools

    # --- boot do app platform (core próprio, raiz .nexus-platform) ------
    # Motor trocado na paridade (plano §5.6/§14 bloco A): platform_core.main
    # substitui nexus.main como entrypoint do worker.
    from platform_core.main import app as nexus_app

    ipc_dir_env = os.environ.get("NEXUS_PLATFORM_IPC_DIR")
    ipc_dir = Path(ipc_dir_env) if ipc_dir_env else Path(uds).parent

    def _write_diagnostics() -> None:
        """Snapshot das tools efetivamente registradas (prova do smoke)."""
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
        """Produção (UIDs distintos): socket acessível ao grupo do gateway."""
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

    import uvicorn

    # timeout_graceful_shutdown: SSE preso sem timeout segurava o shutdown
    # gracioso para sempre — worker órfão sobrevivia ao reaper do gateway
    # (metade do conserto; a outra metade é o SIGKILL em orphans.py).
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
