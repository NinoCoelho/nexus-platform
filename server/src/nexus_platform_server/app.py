# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Gateway FastAPI app — complete wiring (phase 1).

Routers: /auth, /admin, /quota, /internal/llm (LLM proxy), /api (proxy to the
worker over UDS). Contracts in ../../docs — code does not deviate from them without
updating the documents first.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from .errors import ApiProblem, api_problem_handler

from .auth import AuthService
from .classifier import effective_classifier_cfg, get_runtime
from .claude_code import CLAUDE_CODE_HOST, ClaudeCodeTransport
from .config import PlatformConfig
from .db import PlatformStore
from .llm_proxy import router as llm_proxy_router
from .local_models import LocalModels
from .proxy import router as api_proxy_router
from .quota import QuotaEngine
from .relay import RelayHub, router as relay_router
from .backup.boot import RefuseWhileRestarting, apply_pending
from .backup.jobs import Jobs
from .backup.restore import gateway_lock
from .routes_backup import admin_router as backup_admin_router
from .routes_backup import setup_router as backup_setup_router
from .routes_admin import router as admin_router
from .routes_auth import router as auth_router
from .routes_groups import router as groups_router
from .routes_settings import router as settings_router
from .routes_quota import router as quota_router
from .routes_socket import admin_router as socket_admin_router
from .enterprise import Enterprise
from .google_poller import GooglePoller
from .m365_poller import M365Poller
from .routes_identity import router as identity_admin_router
from .routes_kb import router as kb_router
from .routes_google import router as google_router
from .routes_m365 import router as m365_router
from .routes_workflow_python import router as workflow_python_router
from .routes_oidc import router as oidc_router
from .routes_terminal import admin_router as terminal_admin_router
from .routes_terminal import user_router as terminal_user_router
from .terminal_sandbox import TerminalSandbox
from .routes_credentials import user_router as credentials_user_router
from .routes_credentials import admin_router as credentials_admin_router
from .routes_connections import admin_router as connections_admin_router
from .routes_connections import user_router as connections_user_router
from .routes_shared import router as shared_folders_router
from .routes_shared_skills import router as shared_skills_router
from .routes_notices import internal_router as notices_internal_router
from .routes_shared_requests import assignable_router, inbox_router, internal_router as shared_internal_router
from .routes_shared_requests import router as shared_requests_router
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
from .push_apns import build_sender
from .routes_devices import ensure_schema as ensure_push_schema
from .push_turns import router as push_turns_router
from .routes_devices import forget_token as forget_push_token
from .routes_devices import router as devices_router
from .ext_hub import ExtensionHub
from .routes_extension import install_cors as install_ext_cors
from .routes_extension import router as extension_router
from .routes_mobile import router as mobile_router
from .routes_offboarding import admin_router as offboarding_admin_router
from .routes_offboarding import user_router as handover_router
from .routes_meeting import router as meeting_router
from .routes_voice import router as voice_router
from .standalone import StandaloneGuard, background, ensure_local_user
from .events.cron import CronProducer
from .events.dispatcher import Dispatcher
from .events.hooks import satellite_forwarder
from .events.ingress import router as ingress_router
from .events.producer import producer
from .events.routes import router as events_router
from .events.signals import ReleaseAfterAdminChange
from .events.store import EventStore
from .events.turns import shared_turn
from .supervisor import WorkerSupervisor


def create_app(config: PlatformConfig | None = None) -> FastAPI:
    given = config is not None
    config = config or PlatformConfig.load()
    # a restore requested from the web swaps the home now, before any database is opened
    if apply_pending(Path(config.data_dir)) and not given:
        config = PlatformConfig.load()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    # held for the life of the process: a restore cannot swap the home under us
    home_lock = gateway_lock(Path(config.data_dir), exclusive=False)
    home_lock.__enter__()
    store = PlatformStore(config.db_path)
    # Model catalog seed (idempotent): empty table + [[models]]
    # in the toml ⇒ mirrors into the DB. After that the DB is the source of truth
    # (policy in llm_proxy.resolve_model).
    seed_models_from_config(config, store)
    # v2.1 §7.5 migration (idempotent): every model gets a provider — rows
    # without provider_id (legacy toml seed, old databases) are grouped by
    # (base_url, api_key_env) and pointed at derived providers. The seeded glm
    # flash now shows up WITH a provider in the UI.
    derive_providers_from_legacy_models(store)
    ensure_push_schema(store)  # push_devices table (APNs token of the iOS app)
    auth = AuthService(config, store)
    enterprise = Enterprise(config, store, auth)  # Fase 5: OIDC, KB, SharePoint
    quota = QuotaEngine(store)
    relay_hub = RelayHub(config.bridge_tools, store)
    relay_hub.signer = CommandSigner(config.data_dir)  # Tier C: signed commands to the satellite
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

    # Producers only queue; the dispatcher wakes workers and follows each delivery.
    events = EventStore(config.data_dir / "events.db")
    relay_hub.set_hook_forwarder(satellite_forwarder(events, store))
    dispatcher = Dispatcher(events, store, supervisor)
    pollers = (
        M365Poller(enterprise, producer(events, "m365")),
        GooglePoller(enterprise, producer(events, "google")),
    )
    claude_code = ClaudeCodeTransport()  # the host's own CLI, behind a reserved host name
    upstream_client = httpx.AsyncClient(
        timeout=httpx.Timeout(600.0), mounts={f"all://{CLAUDE_CODE_HOST}": claude_code}
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        supervisor.start()
        enterprise.start()
        with contextlib.suppress(Exception):  # background download; never blocks boot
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
        poll_tasks = [asyncio.create_task(p.run_forever(shared_turn(config.data_dir, name)))
                      for name, p in zip(("m365", "google"), pollers, strict=True)]
        cron = CronProducer(events, store)
        poll_tasks.append(asyncio.create_task(cron.run_forever(shared_turn(config.data_dir, "cron"))))
        poll_tasks.append(asyncio.create_task(dispatcher.run_forever()))
        if config.standalone:
            poll_tasks.append(asyncio.create_task(background(_app.state.platform)))
        try:
            yield
        finally:
            for task in poll_tasks:
                task.cancel()
            if sweep_task is not None:
                sweep_task.cancel()
            if terminal_sandbox is not None:
                with contextlib.suppress(Exception):
                    await terminal_sandbox.shutdown()
            await enterprise.stop()
            await supervisor.shutdown()
            if _app.state.platform.local_models is not None:
                await _app.state.platform.local_models.shutdown()
            await upstream_client.aclose()
            close_push = getattr(_app.state.platform.push_sender, "aclose", None)
            if close_push is not None:
                await close_push()

    app = FastAPI(
        title="Nexus Platform Gateway",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,  # single-owner product; no documented public API
        lifespan=lifespan,
    )
    app.add_exception_handler(ApiProblem, api_problem_handler)  # type: ignore[arg-type]
    app.state.platform = SimpleNamespace(
        config=config,
        store=store,
        auth=auth,
        quota=quota,
        supervisor=supervisor,
        events=events,
        relay_hub=relay_hub,
        terminal_sandbox=terminal_sandbox,
        enterprise=enterprise,
        upstream_client=upstream_client,
        claude_code=claude_code,
        # APNs sending, off until [push.apns] names a key
        push_sender=build_sender(config.apns, on_dead_token=lambda t: forget_push_token(store, t)),
        ext_hub=ExtensionHub(),
        local_secret=None,  # standalone app only (standalone.main)
        local_models=LocalModels(config.data_dir, store) if config.standalone else None,
    )
    if config.standalone:
        ensure_local_user(app.state.platform)
    app.state.backup_jobs = Jobs()
    app.state.restarting = False
    app.state.home_lock = home_lock
    boot_id = secrets.token_hex(8)  # lets the restore wizard see that the restart happened
    app.add_middleware(RefuseWhileRestarting, state=app.state)
    app.add_middleware(ReleaseAfterAdminChange, events=events)

    @app.get("/healthz")
    def healthz() -> dict[str, object]:
        return {
            "ok": True,
            "service": "gateway",
            "boot": boot_id,
            "users": store.count_users(),
            "workers": len(supervisor.status()),
        }

    if config.standalone:
        from .routes_local import router as local_router
        from .routes_local_models import router as local_models_router

        app.add_middleware(StandaloneGuard)
        app.include_router(local_router)  # /auth/local/* — the Mac app opens its own session
        app.include_router(local_models_router)
    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(backup_admin_router)  # /admin/backup/*
    app.include_router(backup_setup_router)  # /auth/restore/* (only with zero users)
    app.include_router(groups_router)
    app.include_router(settings_router)
    app.include_router(quota_router)
    app.include_router(credentials_user_router)
    app.include_router(credentials_admin_router)
    app.include_router(connections_user_router)  # /api/connections — before the catch-all /api
    app.include_router(connections_admin_router)
    app.include_router(shared_folders_router)  # /api/shared-folders — before the catch-all /api
    app.include_router(shared_requests_router)
    app.include_router(shared_skills_router)
    app.include_router(inbox_router)
    app.include_router(assignable_router)
    app.include_router(shared_internal_router)
    app.include_router(notices_internal_router)  # /internal/notices
    app.include_router(workflow_python_router)  # /internal/workflows/python
    app.include_router(skills_user_router)
    app.include_router(skills_admin_router)
    app.include_router(catalog_user_router)
    app.include_router(catalog_admin_router)
    app.include_router(models_user_router)  # /api/models — before the catch-all
    app.include_router(models_admin_router)
    app.include_router(providers_admin_router)  # /admin/providers — before the catch-all
    app.include_router(routing_admin_router)  # /admin/routing — before the catch-all
    app.include_router(sessions_router)  # /api/sessions/overview — before the catch-all
    app.include_router(devices_router)  # /api/devices/push — before the catch-all
    app.include_router(push_turns_router)  # /internal/push/events
    app.include_router(satellite_router)
    app.include_router(satellite_approvals_router)  # /api/satellite/approvals, /{id}/desktop-halt
    app.include_router(satellite_app_router)  # /relay/version, /relay/whoami, /download/satellite
    app.include_router(terminal_admin_router)
    app.include_router(terminal_user_router)  # /api/terminal/workspace — before the catch-all /api
    app.include_router(socket_admin_router)
    app.include_router(oidc_router)  # /auth/oidc/* — login Entra ID
    app.include_router(identity_admin_router)  # /admin/identity, /admin/sharepoint
    app.include_router(kb_router)  # /kb/*, /internal/kb/*
    app.include_router(events_router)  # /api/event-queue, /admin/event-queue — before the catch-all
    app.include_router(ingress_router(events, store))  # POST /webhook/{token} (public)
    app.include_router(google_router)  # /google/*, /admin/google — before the catch-all
    app.include_router(m365_router)  # /m365/*, /admin/m365 (+ /internal/m365/*) — before the catch-all
    app.include_router(llm_proxy_router)
    app.include_router(relay_router)
    app.include_router(extension_router)  # /ext/*, /downloads/chrome (remote Chrome extension)
    app.include_router(satellite_public_router)  # POST /satellite/pair (code → token)
    app.include_router(mobile_router)  # /mobile/* (iOS app pairing via QR)
    app.include_router(directory_router)  # /directory/groups|users — before the catch-all
    app.include_router(offboarding_admin_router)  # /admin/offboarding/*
    app.include_router(handover_router)  # /api/handover/* — before the catch-all /api
    app.include_router(dashboards_pub_router)  # /dashboards-pub/*, /d/{slug} — before the SPA fallback
    app.include_router(voice_router)  # /api/voice/ws (WebSocket) — before the catch-all /api
    app.include_router(meeting_router)  # /api/meeting/ws (WebSocket) — same
    install_ext_cors(app)
    # catch-all /api LAST — everything left over goes to the user's worker
    app.include_router(api_proxy_router)

    # Built UI (web/dist) served by the gateway itself — single site at
    # http://<gateway>/, no dev server. API/auth/admin routes already match
    # before; the catch-all below is the SPA fallback.
    web_dist = config.web_dist_dir
    if web_dist is not None:
        from fastapi.responses import FileResponse
        from fastapi.staticfiles import StaticFiles

        app.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="assets")

        @app.get("/{spa_path:path}", include_in_schema=False)
        def spa_fallback(spa_path: str) -> FileResponse:
            candidate = web_dist / spa_path
            if spa_path and candidate.is_file() and web_dist in candidate.resolve().parents:
                # files outside /assets (favicon etc.): always revalidate
                return FileResponse(candidate, headers={"Cache-Control": "no-cache"})
            # index.html points to the hashed bundles: if the browser reuses it from
            # the cache, it keeps running the old JS after a rebuild/deploy.
            return FileResponse(web_dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app
