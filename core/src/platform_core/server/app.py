# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""FastAPI application factory for Nexus.

``create_app()`` is a short composition of named wiring steps: agent handlers
(HITL, terminal, browser, session tools), the trace hook, middleware, ``app.state``,
routers (grouped by domain, order-sensitive), and late-bound agent runners.
All endpoint implementations live in ``server/routes/``; the auth/security
middleware lives in ``server/middleware.py``.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ..agent.ask_user_tool import AskUserHandler
from ..agent.context import CURRENT_SESSION_ID
from ..agent.loop import Agent
from ..agent.page_tool import PageHandler
from ..skills.registry import SkillRegistry
from .app_lifespan import create_lifespan
from .app_subagents import create_bot_consult_runner, create_subagent_runner
from .events import SessionEvent
from .job_tracker import JobTracker, set_global_tracker
from .middleware import (  # noqa: F401  (re-exported: tests/other modules import from here)
    _AUTH_FREE_PATHS,
    AccountLanguageMiddleware,
    LoopbackOrTokenMiddleware,
    SecurityHeadersMiddleware,
    _is_proxied,
    install_middleware,
)
from .session_store import SessionStore
from .settings import SettingsStore

log = logging.getLogger(__name__)

# Router modules under ``server/routes/`` in registration order. Order is load-bearing
# for overlapping paths (first match wins) — pinned by tests/test_app_characterization.py.
_ROUTER_MODULES: tuple[str, ...] = (
    # chat + sessions + vault
    "chat", "chat_slash", "chat_stream", "chat_retry", "settings", "sessions",
    "sessions_vault", "graph", "brain", "vault", "vault_kanban", "vault_calendar",
    "vault_datatable", "vault_dashboard", "vault_dispatch", "vault_history",
    "vault_import", "vault_visualize",
    # config, providers, models
    "config", "catalog", "oauth", "local_creds", "providers", "credentials",
    "site_credentials", "costs", "models", "local_llm", "mlx",
    # notifications, automation
    "notifications", "push", "skill_wizard", "tts", "webhook", "heartbeat",
    "workflows", "event_deliveries", "load", "dashboards", "cookies", "dream", "plans", "mcp", "jobs",
    # platform surface
    "update", "ext", "ext_delegate", "bootstrap", "projects", "bots", "browser", "pair",
    "voice", "meeting",
)


def _effective_yolo_getter(settings_store: SettingsStore) -> Callable[[], bool]:
    """Read ``yolo_mode`` on every call (a callable, not a snapshot) so toggling the
    setting takes effect on the next ``ask_user`` without a restart."""

    def _effective_yolo(unattended: bool | None = None) -> bool:
        # Unattended runs (kanban/calendar/dashboard) use their own flag so
        # the chat YOLO never leaks into work nobody is watching.
        from ..agent.context import UNATTENDED

        from .. import host_policy

        s = settings_store.get()
        if UNATTENDED.get() if unattended is None else unattended:
            return s.yolo_scheduled and host_policy.feature_allowed("can_yolo_jobs")
        return s.yolo_mode and host_policy.feature_allowed("can_yolo_session")

    return _effective_yolo


def _current_call_id(agent: Agent) -> str:
    handler = agent._terminal_handler
    if handler is not None and hasattr(handler, "_on_output"):
        return getattr(handler._on_output, "_call_id", "")
    return ""


def _make_terminal_tool(
    agent: Agent, sessions: SessionStore, yolo_getter: Callable[[], bool],
) -> tuple[Any, dict[str, asyncio.subprocess.Process]]:
    """Build the loom-native TerminalTool plus its live-process registry.

    The registry is keyed by ``"session_id:tool_call_id"`` so the kill endpoint and
    the streaming callback can locate the running subprocess.
    """
    from loom.tools.terminal import TerminalTool

    procs: dict[str, asyncio.subprocess.Process] = {}

    async def _on_terminal_output(stdout: str, stderr: str) -> None:
        session_id = CURRENT_SESSION_ID.get()
        if session_id is None:
            return
        sessions.publish(
            session_id,
            SessionEvent(
                kind="terminal_output",
                data={
                    "stdout": stdout,
                    "stderr": stderr,
                    "call_id": getattr(_on_terminal_output, "_call_id", ""),
                },
            ),
        )

    def _register(proc: asyncio.subprocess.Process) -> None:
        session_id = CURRENT_SESSION_ID.get() or ""
        call_id = _current_call_id(agent)
        if not call_id:
            return
        procs[f"{session_id}:{call_id}"] = proc

    def _unregister() -> None:
        session_id = CURRENT_SESSION_ID.get() or ""
        call_id = _current_call_id(agent)
        if not call_id:
            return
        procs.pop(f"{session_id}:{call_id}", None)

    tool = TerminalTool(
        broker=sessions.broker,
        yolo_getter=yolo_getter,
        on_output=_on_terminal_output,
        proc_register=_register,
        proc_unregister=_unregister,
    )
    return tool, procs


def _make_extract_llm(agent: Agent, nexus_cfg: Any) -> Callable[[str], Awaitable[str]]:
    """Fast-model callable for browser page extraction (compact_model or default)."""

    async def _extract_llm(prompt: str) -> str:
        target = (
            getattr(nexus_cfg.agent, "compact_model", None)
            or getattr(nexus_cfg.agent, "default_model", None)
            or ""
        )
        provider, upstream = agent._resolve_provider(target)
        if provider is None:
            raise RuntimeError(f"no provider for model {target!r}")
        from ..agent.llm import ChatMessage, Role

        msgs = [ChatMessage(role=Role.USER, content=prompt)]

        async def _call(max_tokens: int) -> Any:
            # NO thinking-suppression payload: always-thinking models
            # (e.g. GLM 5.3) reject {"type": "disabled"} with HTTP 400
            # ("cannot be disabled"), which silently killed every
            # fast_call — extract AND the site-notes distiller.
            return await provider.chat(msgs, model=upstream, max_tokens=max_tokens)

        resp = await _call(500)
        content = (resp.content or "").strip()
        stop = str(getattr(resp, "stop_reason", "") or "")
        if not content and (stop == "length" or stop.endswith(".LENGTH")):
            # A thinking model burned the budget reasoning — give it
            # room and take the visible part of the retry.
            resp = await _call(1500)
            content = (resp.content or "").strip()
        return content

    return _extract_llm


def _wire_browser(
    agent: Agent, sessions: SessionStore, ask_user_handler: AskUserHandler, nexus_cfg: Any,
) -> Any | None:
    """computer-use over per-context managed Chrome (``main`` for the coordinator +
    unprojected sessions, one dedicated-profile Chrome per project). Disabled in config
    ⇒ tool not registered (see build_tool_registry) and /browser/* routes 404 (manager
    never set). Returns the manager, or None when disabled."""
    browser_cfg = getattr(nexus_cfg, "browser", None)
    if not (browser_cfg is None or getattr(browser_cfg, "enabled", True)):
        return None
    from ..browser.extract import set_extract_llm
    from ..browser.manager import BrowserManager, set_manager
    from ..browser.tool import BrowserHandler

    manager = BrowserManager(
        base_port=int(getattr(browser_cfg, "cdp_port", 0) or 9223),
        idle_shutdown_minutes=int(getattr(browser_cfg, "idle_shutdown_minutes", 30)),
    )

    def _browser_event_sink(key: str, data: dict[str, Any]) -> None:
        # Attribute browser activity to the session whose turn is
        # running (contextvar, same as _trace); manual actions from the
        # HTTP routes carry no session and land on the pseudo-session
        # "*browser*". The global notifications channel carries both.
        session_id = CURRENT_SESSION_ID.get() or "*browser*"
        sessions.publish(session_id, SessionEvent(kind="browser_event", data={"key": key, **data}))

    manager.event_sink = _browser_event_sink
    set_manager(manager)
    # ask_user is passed for one action: load_cookies confirms before
    # copying the user's logins into a browser profile (same discipline as
    # site_credentials). Without it that action fails closed.
    agent._browser_handler = BrowserHandler(
        manager=manager, session_store=sessions, ask_user=ask_user_handler,
    )
    # Sub-LLM page extraction (browser/page "extract" action).
    set_extract_llm(_make_extract_llm(agent, nexus_cfg))
    return manager


def _wire_agent_handlers(
    agent: Agent, sessions: SessionStore, settings_store: SettingsStore, nexus_cfg: Any,
) -> tuple[AskUserHandler, dict[str, asyncio.subprocess.Process], Any | None]:
    """Late-bind the HITL/terminal/browser/credential handlers onto the agent.

    Constructed-outside-the-app callers (``main.py``) don't know about HITL; building
    the handlers here keeps all server-side wiring in one place. Returns
    ``(ask_user_handler, terminal_procs, browser_manager)`` for ``app.state``.
    """
    yolo_getter = _effective_yolo_getter(settings_store)
    ask_user_handler = AskUserHandler(session_store=sessions, yolo_mode_getter=yolo_getter)
    terminal_tool, terminal_procs = _make_terminal_tool(agent, sessions, yolo_getter)

    agent._ask_user_handler = ask_user_handler
    from ..connections import openapi_adapter as _api_adapter

    _api_adapter.set_approver(ask_user_handler)  # data-changing REST calls ask the human first
    from ..connections import approval_grants

    approval_grants.set_yolo(yolo_getter)
    page_handler = PageHandler(session_store=sessions)
    agent._page_handler = page_handler
    browser_manager = _wire_browser(agent, sessions, ask_user_handler, nexus_cfg)
    # site_credentials — masked HITL prompt + encrypted store + browser fill
    # (CDP debug Chrome / the page tool's real tab). Shares the ask_user and
    # page handlers so YOLO plumbing and panel round-trips stay consistent.
    from ..agent.site_credentials_tool import SiteCredentialsHandler

    agent._site_credentials_handler = SiteCredentialsHandler(
        session_store=sessions, ask_user=ask_user_handler, page=page_handler,
    )
    agent._terminal_handler = terminal_tool
    return ask_user_handler, terminal_procs, browser_manager


def _wire_session_tools(agent: Agent, sessions: SessionStore) -> None:
    """notify_user + the module-level tools that need the live SessionStore."""
    # notify_user — fire-and-forget status pings the agent emits during long
    # operations (TTS when the originating message was voice; toast in every case).
    from ..agent.notify_user_tool import NotifyUserHandler

    agent._notify_user_handler = NotifyUserHandler(session_store=sessions)
    from ..agent.deliver_message_tool import DeliverMessageHandler

    agent._handlers.deliver_message = DeliverMessageHandler(session_store=sessions)
    agent._sessions = sessions

    # fork_session creates a real child session, so the (sync, module-level)
    # tool handler needs the live store — constructing its own would open a
    # duplicate SQLite connection.
    from ..tools.context_tool import set_session_store as _set_ctx_tool_store

    _set_ctx_tool_store(sessions)

    # history_recall reads live history through the same store and arms the
    # compaction-archive FTS index (parts_fts) for cross-session recall.
    from ..tools.history_recall_tool import set_session_store as _set_history_store

    _set_history_store(sessions)

    # Partial output from long-running tools (terminal on the server): the bridge
    # proxy delivers chunks and they become `tool_progress` events on the session.
    from ..agent import tool_progress as _tool_progress

    _tool_progress.set_sink(
        lambda sid, data: sessions.publish(sid, SessionEvent(kind="tool_progress", data=data))
    )


def _install_trace_hook(agent: Agent, sessions: SessionStore) -> None:
    """Route every agent event (iter, tool_call, tool_result, reply) into the SSE
    fanout of whichever session is running the turn (session id from a contextvar set
    in the /chat handler — the Agent stays session-agnostic). Composes with a trace
    hook the caller may already have wired."""

    def _trace(kind: str, data: dict[str, Any]) -> None:
        session_id = CURRENT_SESSION_ID.get()
        if session_id is None:
            return
        # Skip when a ChatTurnRunner is active — it publishes the canonical
        # stream events directly to the bus, so _trace would double-publish.
        if session_id in sessions._trace_suppressed:
            return
        sessions.publish(session_id, SessionEvent(kind=kind, data=data))

    if agent._trace is None:
        agent._trace = _trace
        return
    existing = agent._trace

    def _compose(k: str, d: dict[str, Any]) -> None:
        existing(k, d)
        _trace(k, d)

    agent._trace = _compose


def _build_fastapi(lifespan: Any) -> FastAPI:
    """The bare app + middleware. Single-user app, not a third-party API — FastAPI's
    auto /docs, /redoc, /openapi.json are disabled (they'd let any reachable client
    enumerate the API surface)."""
    app = FastAPI(
        title="nexus",
        version=__import__("nexus").__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    install_middleware(app, os.environ.get("NEXUS_ACCESS_TOKEN", ""))

    @app.exception_handler(PermissionError)
    async def _permission_denied(_request: Request, exc: PermissionError) -> JSONResponse:
        # Raised by the vault for read-only shared folders; without this it surfaced as a 500.
        return JSONResponse({"detail": str(exc) or "permission denied"}, status_code=403)

    return app


def _populate_state(
    app: FastAPI, *, agent: Agent, sessions: SessionStore, settings_store: SettingsStore,
    registry: SkillRegistry, mutable_state: dict[str, Any], graphrag_cfg: Any,
    ask_user_handler: AskUserHandler, terminal_procs: dict[str, Any],
    job_tracker: JobTracker, browser_manager: Any | None,
    publish_job_event: Callable[[str, dict[str, Any]], None],
) -> None:
    """Populate app.state so all Depends() getters in deps.py can read them."""
    app.state.agent = agent
    app.state.sessions = sessions
    app.state.settings_store = settings_store
    app.state.registry = registry
    app.state.mutable_state = mutable_state
    app.state.graphrag_cfg = graphrag_cfg
    app.state.ask_user_handler = ask_user_handler
    app.state.terminal_procs = terminal_procs
    app.state.job_tracker = job_tracker
    # Also install it process-wide, for background work that reaches
    # run_background_turn without a request to inject through (coordinator
    # sweeps, calendar fires, kanban lane runs, dashboard operations).
    set_global_tracker(job_tracker, publish_job_event)
    if browser_manager is not None:
        app.state.browser_manager = browser_manager


def _wire_coordinator(
    app: FastAPI, agent: Agent, sessions: SessionStore, job_tracker: JobTracker, nexus_cfg: Any,
) -> None:
    """Coordinator (master chat) — one session wired to nexus_sessions /
    session_dispatch tools via the module-level service handle."""
    if getattr(nexus_cfg, "coordinator", None) is None:
        return
    from ..coordinator import CoordinatorService, set_service

    coordinator = CoordinatorService(sessions, agent, job_tracker)
    try:
        coordinator.ensure_session()
    except Exception:
        log.exception("coordinator: master session provisioning failed")
    set_service(coordinator)
    app.state.coordinator = coordinator
    log.info("coordinator service enabled (master session %s)", coordinator.session_id)


def _include_routers(app: FastAPI) -> None:
    """Mount every router from ``_ROUTER_MODULES`` (imports first, then includes)."""
    routers = [
        importlib.import_module(f"{__package__}.routes.{name}").router for name in _ROUTER_MODULES
    ]
    for router in routers:
        app.include_router(router)


def _wire_agent_dispatch(agent: Agent, sessions: SessionStore) -> None:
    """dispatch_card tool: needs ``_dispatch_impl`` with the live agent and sessions,
    bound here once the routers are set up."""
    from .routes.vault_dispatch import _dispatch_impl

    async def _agent_dispatcher(*, path: str, card_id: str | None, mode: str) -> dict:
        return await _dispatch_impl(path=path, card_id=card_id, mode=mode, a=agent, store=sessions)

    agent._dispatcher = _agent_dispatcher


def _wire_agent_runners(
    agent: Agent, sessions: SessionStore, job_tracker: JobTracker,
    publish_job_event: Callable[[str, dict[str, Any]], None],
) -> None:
    """spawn_subagents, bot_consult and agent_delegate (job tracking + completion hook)."""
    agent._handlers.subagent_runner = create_subagent_runner(
        agent=agent, sessions=sessions, job_tracker=job_tracker,
        publish_job_event=publish_job_event,
    )
    # bot_consult (coordinated @mentions: owner consults other bots)
    agent._handlers.bot_consult_runner = create_bot_consult_runner(
        agent=agent, sessions=sessions, job_tracker=job_tracker,
        publish_job_event=publish_job_event,
    )
    # agent_delegate async jobs (running-tasks indicator + kill)
    agent._handlers.delegate_job_tracker = job_tracker
    agent._handlers.delegate_publish = publish_job_event

    # Completion hook: publish delegate_done on the originating session and
    # chain a report turn so the agent announces the outcome unprompted.
    from .services.delegate_follow_up import wire_delegate_follow_up

    agent._handlers.delegate_on_complete = wire_delegate_follow_up(
        sessions=sessions, agent=agent, tracker=job_tracker,
        publish_job_event=publish_job_event,
    )


_MAX_DISPATCH_DEPTH = 5


def _install_lane_change_hook(agent: Agent, sessions: SessionStore) -> None:
    """Any cross-lane kanban move (UI drag-drop via PATCH, agent tool via kanban_manage,
    external API client) auto-dispatches the destination lane's prompt if one is set.
    Cycle and depth guards via the DISPATCH_CHAIN contextvar prevent runaway cascades."""
    from ..agent.context import DISPATCH_CHAIN
    from .. import vault_kanban as _vk
    from .routes.vault_dispatch import _dispatch_impl

    def _lane_change_hook(
        *, path: str, card_id: str, src_lane_id: str, dst_lane_id: str,
        dst_lane_prompt: str | None,
    ) -> None:
        if not dst_lane_prompt:
            return
        chain = DISPATCH_CHAIN.get()
        if card_id in chain:
            log.info(
                "lane_change_hook: skipping auto-dispatch for card %s (cycle: already in chain %s)",
                card_id,
                chain,
            )
            return
        if len(chain) >= _MAX_DISPATCH_DEPTH:
            log.warning(
                "lane_change_hook: depth limit reached (%d) for card %s, chain=%s",
                _MAX_DISPATCH_DEPTH,
                card_id,
                chain,
            )
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Sync test context with no event loop — silently skip.
            return
        loop.create_task(
            _dispatch_impl(path=path, card_id=card_id, mode="background", a=agent, store=sessions)
        )

    _vk.set_lane_change_hook(_lane_change_hook)


def _install_bot_assign_hook(agent: Agent, sessions: SessionStore) -> None:
    """A card that gains a ``bot:<handle>`` assignee is run by that bot, whatever its lane does
    (lane automation is irrelevant). Same cycle/depth guards as the lane-change hook; a card that is
    already running is left alone."""
    from .. import vault_kanban as _vk
    from ..agent.context import DISPATCH_CHAIN
    from ..vault_kanban import bot_runs as _bot_runs
    from .routes.vault_dispatch import _dispatch_impl

    def _hook(*, path: str, card_id: str, bot: str) -> None:
        chain = DISPATCH_CHAIN.get()
        if card_id in chain or len(chain) >= _MAX_DISPATCH_DEPTH:
            log.info("bot_assign_hook: skipping card %s (cycle/depth, chain=%s)", card_id, chain)
            return
        try:
            card = _vk.cards._find_card(_vk.read_board(path), card_id)
        except Exception:  # noqa: BLE001
            log.exception("bot_assign_hook: could not read %s", path)
            return
        if card is None or card[1].status == "running":
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # sync context (tests/CLI): nothing to run on

        async def _run() -> None:
            try:
                await _dispatch_impl(path=path, card_id=card_id, mode="background",
                                     a=agent, store=sessions, bot=bot)
            except Exception:  # noqa: BLE001
                log.exception("bot_assign_hook: dispatch to @%s failed for card %s", bot, card_id)

        loop.create_task(_run())

    _vk.set_bot_assign_hook(_hook)
    _vk.add_card_listener(_bot_runs.on_card_event)


def create_app(
    *,
    agent: Agent,
    registry: SkillRegistry,
    sessions: SessionStore | None = None,
    nexus_cfg: Any | None = None,
    provider_registry: Any | None = None,
    settings_store: SettingsStore | None = None,
    graphrag_cfg: Any | None = None,
) -> FastAPI:
    """Build and return the configured FastAPI application instance.

    Composition of named wiring steps (see the helpers above); the order of the
    steps is load-bearing and pinned by ``tests/test_app_characterization.py``.

    Args:
        agent: Agent instance (created in main.py before the app).
        registry: Skill registry; passed to routes via app.state.
        sessions: Session store; created internally if not provided.
        nexus_cfg: Configuration loaded from ``~/.nexus-platform/config.toml``.
        provider_registry: LLM provider registry; None disables multi-provider routing.
        settings_store: Runtime settings store; created internally if None.
        graphrag_cfg: If present, the GraphRAG engine is initialized during lifespan.

    Returns:
        FastAPI application ready to be served.
    """
    sessions = sessions or SessionStore()
    settings_store = settings_store or SettingsStore()
    job_tracker = JobTracker()

    def _publish_job_event(kind: str, data: dict[str, Any]) -> None:
        sessions.publish("__jobs__", SessionEvent(kind=kind, data=data))

    # Mutable dict passed by reference into all route handlers that need to
    # read or update cfg/prov_reg (config, providers, models, routing).
    mutable_state: dict[str, Any] = {"cfg": nexus_cfg, "prov_reg": provider_registry}

    ask_user_handler, terminal_procs, browser_manager = _wire_agent_handlers(
        agent, sessions, settings_store, nexus_cfg
    )
    _wire_session_tools(agent, sessions)
    _install_trace_hook(agent, sessions)

    lifespan = create_lifespan(
        {
            "graphrag_cfg": graphrag_cfg,
            "nexus_cfg": nexus_cfg,
            "mutable_state": mutable_state,
            "agent": agent,
            "sessions": sessions,
            "job_tracker": job_tracker,
            "publish_job_event": _publish_job_event,
        }
    )
    app = _build_fastapi(lifespan)
    _populate_state(
        app, agent=agent, sessions=sessions, settings_store=settings_store, registry=registry,
        mutable_state=mutable_state, graphrag_cfg=graphrag_cfg, ask_user_handler=ask_user_handler,
        terminal_procs=terminal_procs, job_tracker=job_tracker, browser_manager=browser_manager,
        publish_job_event=_publish_job_event,
    )
    _wire_coordinator(app, agent, sessions, job_tracker, nexus_cfg)

    from .kanban_queue import init_queue

    init_queue()
    log.info("kanban queue initialised")

    _include_routers(app)
    _wire_agent_dispatch(agent, sessions)
    _wire_agent_runners(agent, sessions, job_tracker, _publish_job_event)
    _install_lane_change_hook(agent, sessions)
    _install_bot_assign_hook(agent, sessions)

    # ── transcription + bundled UI (catch-all last) ────────────────────────────
    from . import transcribe as _transcribe_mod

    _transcribe_mod.register(app)
    _mount_bundled_ui(app)
    return app


def _resolve_ui_dist() -> Any | None:
    """Locate a built UI (``ui/dist``) — env override or sibling of frontend_dir."""
    import os
    from pathlib import Path

    env = os.environ.get("NEXUS_UI_DIST")
    if env:
        p = Path(env).expanduser()
        if (p / "index.html").is_file():
            return p

    from ..config import get_frontend_dir

    fe = get_frontend_dir()
    if fe is not None:
        dist = fe / "dist"
        if (dist / "index.html").is_file():
            return dist
    return None


def _mount_bundled_ui(app: FastAPI) -> None:
    """Serve a built UI from the backend if ``ui/dist`` is available.

    Registered after all API routes, so explicit routes always win. A catch-all
    GET handler serves static assets and falls back to ``index.html`` for
    client-side routing.
    """
    from starlette.requests import Request  # noqa: F401  (signature type only)
    from starlette.responses import FileResponse, Response

    dist = _resolve_ui_dist()
    if dist is None:
        return

    index_html = dist / "index.html"
    dist_resolved = dist.resolve()
    log.info("Serving bundled UI from %s", dist)

    # Registered as a Starlette route (not a FastAPI route) so FastAPI's
    # parameter introspection doesn't try to coerce ``request`` into a query
    # param. Mounted last, so all explicit API routes win.
    #
    # Cache policy: hashed assets under /assets/ are content-addressed and
    # can be cached forever; index.html / sw.js / manifest.json must always
    # be revalidated so a fresh build's new chunk hashes are picked up
    # instead of clients holding onto vanished filenames.
    async def _spa(request: Request) -> Response:
        ui_path = request.path_params.get("ui_path", "") or ""
        if ui_path:
            try:
                target = (dist / ui_path).resolve()
                target.relative_to(dist_resolved)
                if target.is_file():
                    if ui_path.startswith("assets/"):
                        headers = {"Cache-Control": "public, max-age=31536000, immutable"}
                    else:
                        headers = {"Cache-Control": "no-cache"}
                    return FileResponse(target, headers=headers)
            except (ValueError, OSError):
                pass
        accept = request.headers.get("accept", "")
        if "text/html" in accept or accept == "" or accept == "*/*":
            return FileResponse(index_html, headers={"Cache-Control": "no-cache"})
        return Response(status_code=404)

    app.router.add_route("/{ui_path:path}", _spa, methods=["GET"], include_in_schema=False)
