# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Gateway FastAPI app — wiring completo (fase 1).

Routers: /auth, /admin, /quota, /internal/llm (proxy LLM), /api (proxy ao
worker por UDS). Contratos em ../../docs — código não desvia deles sem
atualizar os documentos primeiro.
"""

from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import httpx
from fastapi import FastAPI

from .errors import ApiProblem, api_problem_handler

from .auth import AuthService
from .classifier import effective_classifier_cfg, get_runtime
from .config import PlatformConfig
from .db import PlatformStore
from .llm_proxy import router as llm_proxy_router
from .proxy import router as api_proxy_router
from .quota import QuotaEngine
from .relay import RelayHub, router as relay_router
from .routes_admin import router as admin_router
from .routes_auth import router as auth_router
from .routes_groups import router as groups_router
from .routes_settings import router as settings_router
from .routes_quota import router as quota_router
from .routes_socket import admin_router as socket_admin_router
from .enterprise import Enterprise
from .routes_identity import router as identity_admin_router
from .routes_kb import router as kb_router
from .routes_oidc import router as oidc_router
from .routes_terminal import admin_router as terminal_admin_router
from .routes_terminal import user_router as terminal_user_router
from .terminal_sandbox import TerminalSandbox
from .routes_credentials import user_router as credentials_user_router
from .routes_credentials import admin_router as credentials_admin_router
from .routes_models import admin_router as models_admin_router
from .routes_models import derive_providers_from_legacy_models, seed_models_from_config
from .routes_models import user_router as models_user_router
from .routes_routing import admin_router as routing_admin_router
from .routes_providers import admin_router as providers_admin_router
from .routes_catalog import admin_router as catalog_admin_router
from .routes_catalog import user_router as catalog_user_router
from .routes_skills import user_router as skills_user_router
from .routes_skills import admin_router as skills_admin_router
from .routes_satellite import public_router as satellite_public_router
from .routes_dashboards import router as dashboards_pub_router
from .routes_directory import router as directory_router
from .signing import CommandSigner
from .routes_satellite import router as satellite_router
from .routes_satellite_approvals import router as satellite_approvals_router
from .routes_satellite_app import router as satellite_app_router
from .routes_sessions import router as sessions_router
from .push_apns import NullPushSender
from .routes_devices import ensure_schema as ensure_push_schema
from .routes_devices import router as devices_router
from .ext_hub import ExtensionHub
from .routes_extension import install_cors as install_ext_cors
from .routes_extension import router as extension_router
from .routes_mobile import router as mobile_router
from .supervisor import WorkerSupervisor


def create_app(config: PlatformConfig | None = None) -> FastAPI:
    config = config or PlatformConfig.load()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    store = PlatformStore(config.db_path)
    # Seed do catálogo de modelos (idempotente): tabela vazia + [[models]]
    # no toml ⇒ espelha para o DB. Depois disso o DB é a fonte da verdade
    # (política em llm_proxy.resolve_model).
    seed_models_from_config(config, store)
    # Migração v2.1 §7.5 (idempotente): todo modelo ganha provedor — linhas
    # sem provider_id (seed toml legado, bancos antigos) são agrupadas por
    # (base_url, api_key_env) e apontadas para provedores derivados. O glm
    # flash semeado passa a aparecer COM provedor na UI.
    derive_providers_from_legacy_models(store)
    ensure_push_schema(store)  # tabela push_devices (token APNs do app iOS)
    auth = AuthService(config, store)
    enterprise = Enterprise(config, store, auth)  # Fase 5: OIDC, KB, SharePoint
    quota = QuotaEngine(store)
    relay_hub = RelayHub(config.bridge_tools, store)
    relay_hub.signer = CommandSigner(config.data_dir)  # Tier C: comandos ao satélite assinados
    terminal_sandbox = (
        TerminalSandbox(
            image=config.terminal_image,
            docker_bin=config.terminal_docker_bin,
            idle_secs=config.terminal_idle_secs,
            egress_dir=config.data_dir / "egress",
        )
        if config.terminal_enabled
        else None
    )
    supervisor = WorkerSupervisor(
        config,
        store,
        satellite_status=lambda uid: bool(relay_hub.user_devices_connected(uid)),
    )
    # §14.1 (live): a satellite connecting/disconnecting rewrites the worker's
    # capability state file, so the next turn's catalog already reflects it.
    relay_hub.set_connection_listener(supervisor.refresh_capability_state)

    async def _forward_hook(user_id: str, body: dict[str, Any]) -> int:
        """hook_event do satélite → worker do dono (canal confiável por socket Unix)."""
        handle = await supervisor.ensure(user_id)
        resp = await handle.client.post("/workflows/events/hook", json=body, timeout=15.0)
        return int(resp.status_code)

    relay_hub.set_hook_forwarder(_forward_hook)
    upstream_client = httpx.AsyncClient(timeout=httpx.Timeout(600.0))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        supervisor.start()
        enterprise.start()
        with contextlib.suppress(Exception):  # download em segundo plano; nunca barra o boot
            cls_cfg = effective_classifier_cfg(_app.state.platform)
            if cls_cfg.implementation == "spawn_router":
                get_runtime(cls_cfg).prepare()
        sweep_task = None
        if terminal_sandbox is not None:
            await terminal_sandbox.reap_orphans()

            async def _terminal_sweep() -> None:
                while True:
                    await asyncio.sleep(max(30, config.sweep_secs))
                    with contextlib.suppress(Exception):
                        await terminal_sandbox.sweep()

            sweep_task = asyncio.create_task(_terminal_sweep())
        try:
            yield
        finally:
            if sweep_task is not None:
                sweep_task.cancel()
            if terminal_sandbox is not None:
                with contextlib.suppress(Exception):
                    await terminal_sandbox.shutdown()
            await enterprise.stop()
            await supervisor.shutdown()
            await upstream_client.aclose()

    app = FastAPI(
        title="Nexus Platform Gateway",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,  # produto single-owner; nenhuma API pública documentada
        lifespan=lifespan,
    )
    app.add_exception_handler(ApiProblem, api_problem_handler)  # type: ignore[arg-type]
    app.state.platform = SimpleNamespace(
        config=config,
        store=store,
        auth=auth,
        quota=quota,
        supervisor=supervisor,
        relay_hub=relay_hub,
        terminal_sandbox=terminal_sandbox,
        enterprise=enterprise,
        upstream_client=upstream_client,
        push_sender=NullPushSender(),  # envio APNs desligado por padrão
        ext_hub=ExtensionHub(),
    )

    @app.get("/healthz")
    def healthz() -> dict[str, object]:
        return {
            "ok": True,
            "service": "gateway",
            "users": store.count_users(),
            "workers": len(supervisor.status()),
        }

    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(groups_router)
    app.include_router(settings_router)
    app.include_router(quota_router)
    app.include_router(credentials_user_router)
    app.include_router(credentials_admin_router)
    app.include_router(skills_user_router)
    app.include_router(skills_admin_router)
    app.include_router(catalog_user_router)
    app.include_router(catalog_admin_router)
    app.include_router(models_user_router)  # /api/models — antes do catch-all
    app.include_router(models_admin_router)
    app.include_router(providers_admin_router)  # /admin/providers — antes do catch-all
    app.include_router(routing_admin_router)  # /admin/routing — antes do catch-all
    app.include_router(sessions_router)  # /api/sessions/overview — antes do catch-all
    app.include_router(devices_router)  # /api/devices/push — antes do catch-all
    app.include_router(satellite_router)
    app.include_router(satellite_approvals_router)  # /api/satellite/approvals, /{id}/desktop-halt
    app.include_router(satellite_app_router)  # /relay/version, /relay/whoami, /download/satellite
    app.include_router(terminal_admin_router)
    app.include_router(terminal_user_router)  # /api/terminal/workspace — antes do catch-all /api
    app.include_router(socket_admin_router)
    app.include_router(oidc_router)  # /auth/oidc/* — login Entra ID
    app.include_router(identity_admin_router)  # /admin/identity, /admin/sharepoint
    app.include_router(kb_router)  # /kb/*, /internal/kb/*
    app.include_router(llm_proxy_router)
    app.include_router(relay_router)
    app.include_router(extension_router)  # /ext/*, /downloads/chrome (extensão Chrome remota)
    app.include_router(satellite_public_router)  # POST /satellite/pair (código → token)
    app.include_router(mobile_router)  # /mobile/* (pareamento do app iOS por QR)
    app.include_router(directory_router)  # /directory/groups|users — antes do catch-all
    app.include_router(dashboards_pub_router)  # /dashboards-pub/*, /d/{slug} — antes do SPA fallback
    install_ext_cors(app)
    # catch-all /api POR ÚLTIMO — tudo que sobra vai pro worker do usuário
    app.include_router(api_proxy_router)

    # UI buildada (web/dist) servida pelo próprio gateway — site único em
    # http://<gateway>/, sem dev server. Rotas de API/auth/admin já casam
    # antes; o catch-all abaixo é o fallback SPA.
    web_dist = config.web_dist_dir
    if web_dist is not None:
        from fastapi.responses import FileResponse
        from fastapi.staticfiles import StaticFiles

        app.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="assets")

        @app.get("/{spa_path:path}", include_in_schema=False)
        def spa_fallback(spa_path: str) -> FileResponse:
            candidate = web_dist / spa_path
            if spa_path and candidate.is_file() and web_dist in candidate.resolve().parents:
                # arquivos fora de /assets (favicon etc.): revalidar sempre
                return FileResponse(candidate, headers={"Cache-Control": "no-cache"})
            # index.html aponta para os bundles com hash: se o navegador o reusar do
            # cache, continua rodando o JS antigo depois de um rebuild/deploy.
            return FileResponse(web_dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app
