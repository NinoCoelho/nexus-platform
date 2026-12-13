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
import os
import sys
import threading
import time
from pathlib import Path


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
    from nexus_platform_worker.local_tools import LOCAL_TOOLS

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
            specs = {spec.name: spec for spec in registry.specs()}
        except Exception:
            specs = {}
        for name in list(specs):
            if name not in LOCAL_TOOLS:
                continue
            try:
                registry.unregister(name)
            except Exception:
                pass
            if name in bridge_tools and gateway_url:
                # PROXY STUB: mesmo spec (o LLM vê a tool normal), execução
                # no satélite via bridge — ausência física segue valendo:
                # nada deste processo executa a tool.
                from nexus.agent._loom_bridge.registry import _SimpleToolHandler
                from nexus_platform_worker.bridge import make_bridge_proxy

                try:
                    registry.register(
                        _SimpleToolHandler(specs[name], make_bridge_proxy(gateway_url, instance_token, name))
                    )
                    bridged.append(name)
                except Exception:
                    pass
        try:
            built.append(sorted(spec.name for spec in registry.specs()))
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

    import uvicorn

    uvicorn.run(nexus_app, uds=uds, log_level="warning", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
