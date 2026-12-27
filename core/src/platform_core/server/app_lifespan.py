# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

from __future__ import annotations

import asyncio
import inspect
import logging
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from ..aio_util import spawn_background

log = logging.getLogger(__name__)


def _startup_local_migration(mutable_state: dict[str, Any], agent: Any) -> None:
    try:
        from ..local_migration import run as _run_local_migration
        migrated = _run_local_migration()
        if migrated.get("config_changed"):
            from ..config_file import load as _load_cfg
            from .routes.config import _rebuild_registry
            _rebuild_registry(_load_cfg(), mutable_state, agent)
    except Exception:
        log.exception("local migration failed")


def _setup_nexus_logging() -> None:
    _nexus_logger = logging.getLogger("nexus")
    if not _nexus_logger.handlers:
        _handler = logging.StreamHandler()
        _handler.setLevel(logging.INFO)
        _nexus_logger.addHandler(_handler)
    _nexus_logger.setLevel(logging.INFO)


def _startup_event_bus() -> None:
    try:
        from . import event_bus
        event_bus.set_loop(asyncio.get_running_loop())
    except Exception:
        log.exception("event_bus setup failed")


def _start_vault_cache_listener() -> asyncio.Task[None]:
    async def _vault_cache_listener() -> None:
        from ..vault_datatable_index import invalidate_cache as _inv_dt
        from . import event_bus as _eb
        q = _eb.subscribe()
        try:
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=30.0)
                except TimeoutError:
                    continue  # poll timeout: just wait again
                if ev.get("type") in ("vault.indexed", "vault.removed"):
                    _inv_dt()
        except asyncio.CancelledError:
            pass  # normal shutdown
        finally:
            _eb.unsubscribe(q)

    return asyncio.create_task(_vault_cache_listener())


async def _startup_reconcile_cards() -> None:
    try:
        from .kanban_queue import reconcile_orphaned_cards
        await asyncio.to_thread(reconcile_orphaned_cards)
    except Exception:
        log.exception("kanban reconcile failed")


def _startup_vault_watcher(nexus_cfg: Any) -> None:
    if not getattr(nexus_cfg, "vault", None) or not nexus_cfg.vault.watch:
        return
    try:
        from .. import vault_watch as _vault_watch
        _vault_watch.start_default(loop=asyncio.get_running_loop())
    except Exception:
        log.exception("vault watcher start failed")


def _shutdown_vault_watcher() -> None:
    try:
        from .. import vault_watch as _vault_watch
        _vault_watch.stop_default()
    except Exception:
        log.exception("vault watcher stop failed")


def _startup_tmp_dir_sweep() -> None:
    # Sweep orphaned import temp dirs. vault_import tracks these in an
    # in-memory dict that's lost on restart, so any crashed/abandoned
    # import leaves a full extracted tree under ~/.nexus-platform/tmp/ forever.
    # The import flow recreates subdirs on demand, so removing the whole
    # tmp root is safe.
    try:
        import shutil

        from .. import home as _home
        _tmp_root = _home.root() / "tmp"
        if _tmp_root.exists():
            shutil.rmtree(_tmp_root, ignore_errors=True)
    except Exception:
        log.exception("tmp dir sweep failed")


async def _startup_local_llm(mutable_state: dict[str, Any], agent: Any) -> None:
    skip_local_llm = bool(os.environ.get("NEXUS_SKIP_LOCAL_LLM_RESTART"))

    if not skip_local_llm:
        try:
            from ..local_llm import manager as _local_mgr
            reaped = await asyncio.to_thread(_local_mgr.reap_orphans)
            if reaped:
                log.info("[local_llm] reaped %d orphan(s): %s", len(reaped), reaped)
        except Exception:
            log.exception("local_llm orphan reap failed")

    if not skip_local_llm:
        try:
            from ..local_llm.binary_update import check_latest
            await asyncio.to_thread(check_latest)
        except Exception:
            log.debug("binary update check failed", exc_info=True)

    if not skip_local_llm:
        try:
            from ..local_llm import manager as _local_mgr

            def _restart_blocking() -> int:
                return _local_mgr.restart_local_models()

            started = await asyncio.to_thread(_restart_blocking)
            if started > 0:
                from ..config_file import load as _load_cfg
                from .routes.config import _rebuild_registry
                _rebuild_registry(_load_cfg(), mutable_state, agent)
                log.info("[local_llm] restarted %d local model(s) at startup", started)
            else:
                _local_mgr.cleanup_stale_config()
        except Exception:
            log.exception("local_llm restart failed")


async def _startup_ocr() -> None:
    import os

    if os.environ.get("NEXUS_DISABLE_OCR"):
        # Embedded/headless boot (server workers, containers): skip the
        # chandra-ocr GGUF download + local server — GBs per worker home.
        log.info("[ocr_server] disabled via NEXUS_DISABLE_OCR")
        return
    try:
        from ..ocr_server import (
            cleanup_config_entries,
            download_if_missing,
            migrate_from_local_llm,
        )
        from ..ocr_server import (
            start as ocr_start,
        )

        def _ocr_bootstrap() -> None:
            migrated = migrate_from_local_llm()
            if migrated:
                cleanup_config_entries()
            download_if_missing()
            ocr_start()

        await asyncio.to_thread(_ocr_bootstrap)
    except Exception:
        log.exception("[ocr_server] bootstrap failed")


def _sweep_hitl_store(store: Any) -> int:
    """Cancel expired parked HITL requests, re-publish live ones, trim old rows.

    Returns the number of re-published requests.
    """
    from datetime import datetime

    from .events import SessionEvent as _SE

    now_iso = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    re_published = 0
    for row in store.list_all_pending():
        deadline = row.get("deadline_at")
        if deadline and deadline < now_iso:
            store.cancel_hitl_pending(
                row["request_id"], reason="expired",
            )
            store.publish(
                row["session_id"],
                _SE(
                    kind="user_request_cancelled",
                    data={
                        "request_id": row["request_id"],
                        "reason": "expired",
                    },
                ),
            )
            continue
        ev_data: dict[str, Any] = {
            "request_id": row["request_id"],
            "prompt": row["prompt"],
            "kind": row["kind"],
            "choices": row.get("choices"),
            "default": row.get("default"),
            "timeout_seconds": row.get("timeout_seconds"),
        }
        if row.get("kind") == "form":
            ev_data["fields"] = row.get("fields")
            ev_data["form_title"] = row.get("form_title")
            ev_data["form_description"] = row.get("form_description")
        store.publish(
            row["session_id"], _SE(kind="user_request", data=ev_data),
        )
        re_published += 1
    store.trim_hitl_pending(keep_days=30)
    orphaned = store.reap_orphaned_hitl_events()
    if orphaned:
        log.info("reaped %d orphaned hitl_events (no live request after restart)", orphaned)
    store.trim_hitl_events()
    cleaned_errs = store.cleanup_old_llm_errors(keep_days=90)
    if cleaned_errs:
        log.info("cleaned up %d old llm_errors rows (>90d)", cleaned_errs)
    # Rate-limit parks whose resume timer died with a restart and
    # whose window is long past — the parking turn (sweep) re-runs
    # on its own schedule, so an ancient park is just stale state.
    expired_parks = store.expire_stale_parks(max_age_hours=24)
    if expired_parks:
        log.info("expired %d stale rate-limit park(s) (>24h)", expired_parks)
    return re_published


def _startup_bot_messages(sessions: Any) -> None:
    from .services.bot_messages import BotMessages, set_service

    try:
        svc = BotMessages(sessions)
        svc.start()
        set_service(svc)
    except Exception:
        log.exception("bot messages: outbox not started")


async def _shutdown_bot_messages() -> None:
    from .services.bot_messages import get_service, set_service

    svc = get_service()
    if svc is not None:
        set_service(None)
        await svc.stop()


def _startup_hitl_sweep(sessions: Any) -> None:
    try:
        re_published = _sweep_hitl_store(sessions)
        if re_published:
            log.info(
                "[hitl] re-published %d parked request(s) at startup",
                re_published,
            )
    except Exception:
        log.exception("hitl parked sweep failed")


async def _prefetch_builtin_embedder() -> None:
    if os.environ.get("NEXUS_HEADLESS_BOOT"):
        return  # worker boot: no warmup that downloads a model at boot
    try:
        from ..agent.builtin_embedder import get_builtin_embedder
        await get_builtin_embedder().embed(["__warmup__"])
        log.info("[startup] builtin embedder cache warm")
    except Exception:
        log.warning("[startup] builtin embedder prefetch failed", exc_info=True)


def _warm_list_caches() -> None:
    try:
        from ..vault_datatable_index import warm_cache as _warm_dt
        _warm_dt()
    except Exception:
        log.debug("[startup] datatable cache warm failed", exc_info=True)


def _schedule_graphrag_warmups() -> None:
    """Detached warmups (embedder, piper voices, list caches) — never fatal."""
    spawn_background(_prefetch_builtin_embedder(), name="prefetch-builtin-embedder", logger=log)

    try:
        if not os.environ.get("NEXUS_HEADLESS_BOOT"):
            from ..tts.voice_setup import bootstrap_default_voices
            spawn_background(bootstrap_default_voices(), name="bootstrap-default-voices", logger=log)
        else:
            log.info("[startup] piper voice prefetch skipped (NEXUS_HEADLESS_BOOT)")
    except Exception:
        log.warning("[startup] piper voice prefetch failed", exc_info=True)

    try:
        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, _warm_list_caches)
    except Exception:
        log.debug("could not schedule list-cache warmup", exc_info=True)


async def _startup_graphrag(graphrag_cfg: Any, nexus_cfg: Any) -> None:
    if graphrag_cfg is None:
        return
    try:
        from ..agent.graphrag_manager import initialize

        log.info("Initializing GraphRAG engine...")
        await initialize(nexus_cfg)
        log.info("GraphRAG engine initialized")
    except Exception:
        log.exception("GraphRAG initialization failed")
    _schedule_graphrag_warmups()


def _quarantine_db(db_path: Any) -> None:
    """Rename a corrupt SQLite DB (plus -wal/-shm) aside so a fresh one is
    recreated. Syncthing-synced WAL files made this the #1 bootstrap killer."""
    from datetime import datetime as _dt
    import sys

    ts = _dt.now().strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if not p.exists():
            continue
        try:
            p.rename(p.with_name(f"{p.name}.corrupt-{ts}"))
        except OSError as e:
            log.warning("quarantine rename failed for %s: %s", p.name, e)
            # On Windows a held lock makes rename fail; try unlink, then
            # fall back to a unique name so the next attempt doesn't collide.
            try:
                p.unlink(missing_ok=True)
            except OSError as e2:
                log.warning("quarantine unlink also failed for %s: %s", p.name, e2)
                if sys.platform == "win32":
                    # Uniquely-named fallback so we don't retry the same locked file
                    import uuid
                    fallback = p.with_name(f"{p.name}.locked-{uuid.uuid4().hex[:8]}")
                    try:
                        p.rename(fallback)
                        log.info("quarantined %s to %s", p.name, fallback.name)
                    except OSError as e3:
                        log.error("all quarantine attempts failed for %s: %s", p.name, e3)


def _open_heartbeat_store(cls: Any, db_path: Path, label: str) -> Any:
    """Open a heartbeat-related SQLite store, self-healing corruption:
    quarantine the bad file and retry (up to 3 attempts) instead of leaving
    the whole scheduler dead."""
    import sqlite3

    last_exc: Exception | None = None
    for attempt in range(3):
        # Pre-validate the file with a throwaway connection that we properly
        # close, so the handle is ours to release before quarantining. Without
        # this, loom's HeartbeatStore.__init__ leaves self._db open and
        # unreferenced when the PRAGMA raises, and on Windows the file lock
        # persists — making quarantine fail silently and the scheduler stay dead.
        if db_path.exists():
            conn = None
            try:
                conn = sqlite3.connect(db_path, timeout=5.0)
                conn.execute("PRAGMA quick_check").fetchone()
            except sqlite3.DatabaseError as pre_exc:
                log.warning(
                    "heartbeat %s store pre-validation failed (%s) — quarantining",
                    label, pre_exc,
                )
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        pass  # closing on shutdown; connection may already be closed
                _quarantine_db(db_path)
                continue
            finally:
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        pass  # closing on shutdown; connection may already be closed

        try:
            return cls(db_path)
        except sqlite3.DatabaseError as exc:
            last_exc = exc
            log.error(
                "heartbeat %s store unusable (%s) — quarantining and retrying (attempt %d/3)",
                label, exc, attempt + 1,
            )
            _quarantine_db(db_path)
    assert last_exc is not None
    raise last_exc


async def _retry_heartbeat_bootstrap(
    app: Any, agent: Any, sessions: Any, job_tracker: Any, publish_job_event: Any,
) -> None:
    """Keep retrying heartbeat bootstrap every 60s until it succeeds.

    The pre-existing behaviour was one silent failure at startup and zero
    scheduling until the next daemon restart — sometimes for days."""
    attempt = 0
    while True:
        await asyncio.sleep(60)
        attempt += 1
        try:
            scheduler = _startup_heartbeat_calendar(
                app, agent, sessions, job_tracker, publish_job_event,
            )
        except Exception:
            log.exception("heartbeat bootstrap retry %d crashed", attempt)
            scheduler = None
        if scheduler is not None:
            app.state.heartbeat_degraded = False
            log.info("heartbeat bootstrap recovered after %d retry(ies)", attempt)
            return
        log.warning("heartbeat bootstrap still failing (retry %d) — scheduling degraded", attempt)


def _make_calendar_dispatcher(
    agent: Any, sessions: Any, job_tracker: Any, publish_job_event: Any, stores: dict[str, Any],
):
    """Calendar-trigger dispatcher: fire-log + job-tracker bookkeeping around ``_dispatch_impl``.

    ``stores["log"]`` is filled in later by the bootstrap (the dispatcher is registered
    before the stores are opened, exactly as the original closure over ``log_store``).
    """
    from .routes.vault_dispatch import _dispatch_impl as _cal_dispatch

    async def _calendar_dispatcher(
        *,
        path: str,
        event_id: str,
        mode: str = "background",
        occurrence_start: str | None = None,
    ) -> dict:
        import time as _time

        from .. import vault_calendar as _vc
        log_store = stores["log"]
        event_title = ""
        try:
            _cal = _vc.read_calendar(path)
            _found = _vc.find_event(_cal, event_id)
            if _found:
                event_title = _found[0].title
        except Exception:
            log.debug("calendar event title lookup failed", exc_info=True)
        _log_id = log_store.log_fire(
            heartbeat_id="calendar_trigger",
            event_id=event_id,
            event_title=event_title,
            calendar_path=path,
        )
        _t0 = _time.monotonic()
        _cal_job_id = job_tracker.start(
            type="calendar",
            label=event_title or "Calendar trigger",
            session_id=None,
            extra={"event_id": event_id, "calendar_path": path},
            publish_fn=publish_job_event,
        )
        try:
            result = await _cal_dispatch(
                path=path, card_id=None, event_id=event_id,
                mode=mode, a=agent, store=sessions,
                occurrence_start=occurrence_start,
            )
            _sid = result.get("session_id")
            if _sid:
                log_store.update_session_id(_log_id, _sid)
            log_store.update_status(
                _log_id, status="done",
                duration_ms=int((_time.monotonic() - _t0) * 1000),
            )
            return result
        except Exception as _dispatch_err:
            log_store.update_status(
                _log_id, status="failed",
                error=str(_dispatch_err),
                duration_ms=int((_time.monotonic() - _t0) * 1000),
            )
            raise
        finally:
            job_tracker.done(_cal_job_id, publish_fn=publish_job_event)

    return _calendar_dispatcher


def _make_calendar_notifier(sessions: Any):
    from .events import SessionEvent

    def _calendar_notifier(payload: dict) -> None:
        # Route the SSE event kind from the payload type so the UI
        # can distinguish persistent alarm cards (calendar_alarm)
        # from fire-and-forget agent-fire alerts (calendar_alert).
        kind = "calendar_alarm" if payload.get("type") == "calendar_alarm" else "calendar_alert"
        event = SessionEvent(kind=kind, data=payload)
        sessions.publish("__calendar__", event)

    return _calendar_notifier


def _open_heartbeat_stores(stores: dict[str, Any]) -> Any:
    """Create the heartbeat registry and open the state / fire-log / alarm stores.

    Fills ``stores`` (``state``/``log``/``alarm``) as each opens and returns the registry.
    """
    from loom.heartbeat import HeartbeatRegistry, HeartbeatStore

    from ..alarm_store import AlarmStore
    from ..calendar_runtime import set_alarm_store as _set_cal_alarm_store
    from ..heartbeat_drivers import DRIVERS_DIR
    from ..heartbeat_log import HeartbeatLogStore

    heartbeats_dir = Path("~/.nexus-platform/heartbeats").expanduser()
    heartbeats_dir.mkdir(parents=True, exist_ok=True)
    db_path = Path("~/.nexus-platform/heartbeat.db").expanduser()
    registry = HeartbeatRegistry(
        heartbeats_dir=heartbeats_dir,
        additional_dirs=[DRIVERS_DIR],
    )
    registry.scan()
    stores["state"] = _open_heartbeat_store(HeartbeatStore, db_path, "state")
    stores["log"] = _open_heartbeat_store(HeartbeatLogStore, db_path, "fire-log")
    stores["alarm"] = _open_heartbeat_store(AlarmStore, db_path, "alarm")
    _set_cal_alarm_store(stores["alarm"])
    return registry


def _launch_heartbeat_scheduler(
    app: FastAPI, agent: Any, sessions: Any, registry: Any, stores: dict[str, Any],
) -> Any:
    """Start the loom scheduler and publish it (and the stores) on ``app.state``.

    The platform runner (``heartbeat_runner.py``) turns user-heartbeat events
    into real background agent turns; bundled drivers keep doing their own work.
    """
    from loom.heartbeat import HeartbeatManager

    from .heartbeat_runner import PlatformHeartbeatScheduler

    store = stores["state"]

    scheduler = PlatformHeartbeatScheduler(
        registry, store,
        sessions=sessions, agent=agent, log_store=stores["log"],
        tick_interval=60.0,
    )
    scheduler.start()
    app.state.heartbeat_scheduler = scheduler
    app.state.heartbeat_registry = registry
    app.state.heartbeat_store = store
    app.state.heartbeat_log_store = stores["log"]
    app.state.alarm_store = stores["alarm"]

    def _hb_manager_getter():
        return HeartbeatManager(registry=registry, store=store)

    agent._handlers.hb_manager_getter = _hb_manager_getter
    return scheduler


def _startup_heartbeat_calendar(
    app: FastAPI,
    agent: Any,
    sessions: Any,
    job_tracker: Any,
    publish_job_event: Any,
) -> Any:
    scheduler = None
    try:
        from .. import vault_calendar
        from ..calendar_runtime import set_dispatcher as _set_cal_dispatcher
        from ..calendar_runtime import set_notifier as _set_cal_notifier

        # Calendar bootstrap issues (bad markdown, tz edge cases) must never
        # take the heartbeat scheduler down with them.
        try:
            vault_calendar.ensure_default_calendar()
            vault_calendar.sweep_missed(grace_minutes=5)
        except Exception:
            log.exception("calendar bootstrap (default calendar / missed sweep) failed — continuing")

        stores: dict[str, Any] = {}
        _set_cal_dispatcher(
            _make_calendar_dispatcher(agent, sessions, job_tracker, publish_job_event, stores)
        )
        _set_cal_notifier(_make_calendar_notifier(sessions))

        registry = _open_heartbeat_stores(stores)
        scheduler = _launch_heartbeat_scheduler(app, agent, sessions, registry, stores)

        log.info("heartbeat scheduler started (calendar_trigger registered)")
        app.state.heartbeat_degraded = False
    except Exception:
        log.exception("heartbeat / calendar bootstrap failed — retrying every 60s in background")
        app.state.heartbeat_degraded = True
        try:
            app.state.heartbeat_bootstrap_task = asyncio.create_task(
                _retry_heartbeat_bootstrap(
                    app, agent, sessions, job_tracker, publish_job_event,
                )
            )
        except RuntimeError:
            pass  # no running event loop (unit tests) — nothing to retry on
    return scheduler


def _notice_orphan_workflows() -> None:
    """Boot notice: list vault files still declaring ``workflow-plugin``.

    The workflow engine was removed; recurring automation now lives in
    heartbeat schedules (``manage_heartbeat``) and calendar events with
    ``assignee: agent``. The user's markdown is never deleted — this
    surfaces the orphans at startup so they can be rebuilt instead of
    being discovered broken weeks later. Fires only while orphans exist,
    so it self-silences once they are rebuilt or removed.
    """
    try:
        from ..home import vault_root

        root = vault_root()
        if not root.exists():
            return
        orphans: list[str] = []
        for p in sorted(root.rglob("*.md")):
            parts = p.relative_to(root).parts
            if any(part.startswith(".") or part == "_system" for part in parts):
                continue
            try:
                with open(p, encoding="utf-8") as fh:
                    head = fh.read(500)
            except Exception:
                continue  # unreadable file: skip it
            if head.startswith("---") and "workflow-plugin" in head:
                orphans.append(p.relative_to(root).as_posix())
        if orphans:
            shown = ", ".join(orphans[:10]) + (" …" if len(orphans) > 10 else "")
            log.warning(
                "workflow engine removed: %d vault file(s) declare "
                "workflow-plugin and will no longer run — rebuild them as "
                "heartbeat schedules or calendar events: %s",
                len(orphans), shown,
            )
    except Exception:
        log.debug("workflow orphan notice failed", exc_info=True)


async def _startup_mcp_manager(nexus_cfg: Any, agent: Any, app: FastAPI) -> Any:
    mcp_manager = None
    try:
        from ..mcp_lifecycle import build_mcp_manager, start_mcp
        mcp_mgr = build_mcp_manager(nexus_cfg)
        if mcp_mgr is not None:
            tool_reg = getattr(agent._loom, "_tools", None)
            if tool_reg is not None:
                await start_mcp(mcp_mgr, tool_reg, agent=agent)
                mcp_manager = mcp_mgr
                app.state.mcp_manager = mcp_manager
    except Exception:
        log.exception("MCP bootstrap failed")
    return mcp_manager


def _startup_mcp_server_mode(nexus_cfg: Any, agent: Any, store: Any, job_tracker: Any, main_loop: Any) -> None:
    try:

        from ..mcp_lifecycle import start_mcp_server
        tool_reg = getattr(agent._loom, "_tools", None)
        if tool_reg is not None:
            from ..home import sessions_db
            from ..server.project_store import ProjectStore

            start_mcp_server(
                nexus_cfg,
                tool_reg,
                chat_deps={
                    "agent": agent,
                    "store": store,
                    "tracker": job_tracker,
                    "project_store": ProjectStore(sessions_db()),
                    "main_loop": main_loop,
                },
            )
    except Exception:
        log.exception("MCP server mode failed")


def _discovery_targets(nexus_cfg: Any) -> list[tuple[str, str]]:
    """Providers whose context windows can be discovered at runtime.

    Today that's LM Studio only (``catalog_id = "lmstudio"``): its native
    ``/api/v0/models`` reports the per-model window, and OpenAI-compat
    servers in general don't. A hand-written config without ``catalog_id``
    opts out silently — probing arbitrary local servers would 404-spam the
    log every cycle.
    """
    targets: list[tuple[str, str]] = []
    for name, pcfg in (getattr(nexus_cfg, "providers", None) or {}).items():
        if getattr(pcfg, "catalog_id", "") != "lmstudio":
            continue
        base_url = (getattr(pcfg, "base_url", "") or "").strip()
        if base_url:
            targets.append((str(name), base_url))
    return targets


def _startup_context_window_discovery(nexus_cfg: Any) -> asyncio.Task[None] | None:
    """Discover context windows for local LLM servers (LM Studio).

    Configured ``[[models]].context_window`` wins (checked first by
    ``effective_context_window``); this fills the gap for models the static
    registry can't classify — a 256K nemotron fell to the 32K fallback and
    thrashed on a ~10K usable budget (2026-11-21). The task fetches
    immediately, then re-fetches on the module TTL so a model reloaded with
    a different context lands without a daemon restart. Failures are soft:
    LM Studio being off must not break startup.
    """
    from ..agent.discovered_windows import TTL_SECONDS, refresh

    targets = _discovery_targets(nexus_cfg)
    if not targets:
        return None

    async def _refresh_loop() -> None:
        while True:
            for pname, base_url in targets:
                try:
                    await refresh(pname, base_url)
                except Exception:
                    log.exception("context-window refresh failed for %s", pname)
            await asyncio.sleep(TTL_SECONDS)

    log.info(
        "context-window discovery: %d provider target(s): %s",
        len(targets), [name for name, _ in targets],
    )
    return asyncio.create_task(_refresh_loop())


def _shutdown_context_window_discovery(task: asyncio.Task[None] | None) -> None:
    if task is not None:
        task.cancel()


def _shutdown_vault_cache(task: asyncio.Task[None]) -> None:
    task.cancel()


def _shutdown_heartbeat(app: Any) -> None:
    retry_task = getattr(app.state, "heartbeat_bootstrap_task", None)
    if retry_task is not None:
        retry_task.cancel()
        app.state.heartbeat_bootstrap_task = None
    scheduler = getattr(app.state, "heartbeat_scheduler", None)
    if scheduler is not None:
        try:
            scheduler.stop()
        except Exception:
            log.exception("heartbeat scheduler stop failed")


def _shutdown_local_llm() -> None:
    try:
        from ..local_llm import manager as _local_mgr
        _local_mgr.stop_all()
    except Exception:
        log.exception("local_llm stop_all failed")


def _shutdown_ocr() -> None:
    try:
        from ..ocr_server import stop as _ocr_stop
        _ocr_stop()
    except Exception:
        log.exception("[ocr_server] stop failed")


def _shutdown_memory_store() -> None:
    from ..agent.memory import close_memory_store
    close_memory_store()


def _shutdown_dream_store() -> None:
    try:
        from ..dream.engine import close_store as _close_dream_store
        _close_dream_store()
    except Exception:
        log.exception("dream store close failed")


async def _shutdown_mcp(mcp_manager: Any) -> None:
    if mcp_manager is not None:
        try:
            from ..mcp_lifecycle import stop_mcp
            await stop_mcp(mcp_manager)
        except Exception:
            log.exception("MCP shutdown failed")


async def _shutdown_browser(app: FastAPI) -> None:
    """Stop managed-Chrome instances (idle reaper + open CDP sockets).

    Best-effort: a Chrome left running is harmless — the next app start
    probe-reuses it (crash-safe by design).
    """
    manager = getattr(app.state, "browser_manager", None)
    if manager is None:
        return
    try:
        await asyncio.wait_for(manager.stop_all(), timeout=10.0)
    except Exception:
        log.exception("browser manager shutdown failed")


@dataclass
class _LifespanCtx:
    """Inputs plus the handles that startup steps hand to shutdown steps."""

    app: FastAPI
    graphrag_cfg: Any
    cfg: Any
    mutable_state: dict[str, Any]
    agent: Any
    sessions: Any
    job_tracker: Any
    publish_job_event: Any
    main_loop: asyncio.AbstractEventLoop
    vault_cache_task: Any = None
    mcp_manager: Any = None
    discovery_task: Any = None


async def _step_vault_cache(c: _LifespanCtx) -> None:
    c.vault_cache_task = _start_vault_cache_listener()


async def _step_schedulers(c: _LifespanCtx) -> None:
    """Workflow triggers, dashboard republish, heartbeat/calendar scheduler.

    The gateway sets NEXUS_PLATFORM_NO_SCHEDULERS for offboarded accounts (read-only
    handover worker): nothing may fire on its own.
    """
    if os.environ.get("NEXUS_PLATFORM_NO_SCHEDULERS"):
        log.info("[startup] schedulers disabled (NEXUS_PLATFORM_NO_SCHEDULERS)")
        return
    from .workflow_wiring import start_workflows
    start_workflows(c.app, c.agent, c.sessions)
    from .dashboard_wiring import start_dashboards
    await start_dashboards(c.app, c.agent)
    _startup_heartbeat_calendar(c.app, c.agent, c.sessions, c.job_tracker, c.publish_job_event)


async def _step_mcp(c: _LifespanCtx) -> None:
    c.mcp_manager = await _startup_mcp_manager(c.cfg, c.agent, c.app)
    _startup_mcp_server_mode(c.cfg, c.agent, c.sessions, c.job_tracker, c.main_loop)


async def _step_discovery(c: _LifespanCtx) -> None:
    c.discovery_task = _startup_context_window_discovery(c.cfg)


async def _step_stop_workflows(c: _LifespanCtx) -> None:
    from .workflow_wiring import stop_workflows
    await stop_workflows(c.app)


async def _step_stop_dashboards(c: _LifespanCtx) -> None:
    from .dashboard_wiring import stop_dashboards
    await stop_dashboards(c.app)


# Ordered steps: ``(name, callable(ctx))``. The callables look the real step up in module
# globals at call time (so they stay patchable) and may be sync or async. Any exception in a
# startup step propagates and aborts startup (steps that must not be fatal swallow their own
# errors internally); shutdown runs in ``finally`` in the listed order and — as before — an
# exception in one shutdown step aborts the remaining ones.
_STARTUP_STEPS: tuple[tuple[str, Callable[[_LifespanCtx], Any]], ...] = (
    ("local_migration", lambda c: _startup_local_migration(c.mutable_state, c.agent)),
    ("nexus_logging", lambda c: _setup_nexus_logging()),
    ("event_bus", lambda c: _startup_event_bus()),
    ("vault_cache_listener", lambda c: _step_vault_cache(c)),
    ("tmp_dir_sweep", lambda c: _startup_tmp_dir_sweep()),
    ("vault_watcher", lambda c: _startup_vault_watcher(c.cfg)),
    ("reconcile_cards", lambda c: _startup_reconcile_cards()),
    ("local_llm", lambda c: _startup_local_llm(c.mutable_state, c.agent)),
    ("ocr", lambda c: _startup_ocr()),
    # before the sweep: it re-publishes parked questions, which are notices too
    ("bot_messages", lambda c: _startup_bot_messages(c.sessions)),
    ("hitl_sweep", lambda c: _startup_hitl_sweep(c.sessions)),
    ("graphrag", lambda c: _startup_graphrag(c.graphrag_cfg, c.cfg)),
    ("orphan_workflows_notice", lambda c: _notice_orphan_workflows()),
    ("schedulers", lambda c: _step_schedulers(c)),
    ("mcp", lambda c: _step_mcp(c)),
    ("context_window_discovery", lambda c: _step_discovery(c)),
)

_SHUTDOWN_STEPS: tuple[tuple[str, Callable[[_LifespanCtx], Any]], ...] = (
    ("context_window_discovery", lambda c: _shutdown_context_window_discovery(c.discovery_task)),
    ("vault_cache", lambda c: _shutdown_vault_cache(c.vault_cache_task)),
    ("vault_watcher", lambda c: _shutdown_vault_watcher()),
    ("heartbeat", lambda c: _shutdown_heartbeat(c.app)),
    ("workflows", lambda c: _step_stop_workflows(c)),
    ("dashboards", lambda c: _step_stop_dashboards(c)),
    ("bot_messages", lambda c: _shutdown_bot_messages()),
    ("local_llm", lambda c: _shutdown_local_llm()),
    ("ocr", lambda c: _shutdown_ocr()),
    ("memory_store", lambda c: _shutdown_memory_store()),
    ("dream_store", lambda c: _shutdown_dream_store()),
    ("mcp", lambda c: _shutdown_mcp(c.mcp_manager)),
    ("browser", lambda c: _shutdown_browser(c.app)),
    ("agent_close", lambda c: c.agent.aclose()),
)


async def _run_steps(steps: tuple[tuple[str, Callable[[_LifespanCtx], Any]], ...], ctx: _LifespanCtx) -> None:
    for _name, step in steps:
        result = step(ctx)
        if inspect.isawaitable(result):
            await result


def create_lifespan(state: dict[str, Any]):
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ctx = _LifespanCtx(
            app=app,
            graphrag_cfg=state["graphrag_cfg"],
            cfg=state["nexus_cfg"],
            mutable_state=state["mutable_state"],
            agent=state["agent"],
            sessions=state["sessions"],
            job_tracker=state["job_tracker"],
            publish_job_event=state["publish_job_event"],
            main_loop=asyncio.get_running_loop(),
        )
        log.info("Lifespan starting (graphrag_cfg=%s)", "present" if ctx.graphrag_cfg is not None else "None")

        await _run_steps(_STARTUP_STEPS, ctx)
        try:
            yield
        finally:
            await _run_steps(_SHUTDOWN_STEPS, ctx)

    return lifespan
