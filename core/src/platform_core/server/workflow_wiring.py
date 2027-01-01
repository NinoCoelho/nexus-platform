# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Late-bound wiring of the workflow service into the running server.

Kept out of ``app_lifespan`` so the lifespan only gains a one-line call. The
service needs the agent (tool registry + turns) and the session store, which
only exist once the app is built.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..home import root as home_root
from ..home import vault_root
from ..workflows import python_stage
from ..workflows.service import WorkflowService
from ..workflows.store import WorkflowStore

log = logging.getLogger(__name__)

_SERVICE: WorkflowService | None = None


def get_service() -> WorkflowService | None:
    return _SERVICE


def set_service(svc: WorkflowService | None) -> None:
    global _SERVICE
    _SERVICE = svc


def start_workflows(app: Any, agent: Any, sessions: Any) -> WorkflowService | None:
    """Build the service and expose it on the agent handlers + ``app.state``."""
    try:
        store = WorkflowStore(home_root() / "workflows.db")

        async def tool_call(name: str, args: dict[str, Any]) -> str:
            reg = getattr(agent._loom, "_tools", None)
            if reg is None:
                raise RuntimeError("tool registry not available")
            res = await reg.dispatch(name, args)
            if getattr(res, "is_error", False):
                raise RuntimeError(res.to_text()[:500])
            return res.to_text()

        async def agent_turn(
            goal: str,
            ctx: dict[str, Any],
            bot: str | None = None,
            model: str | None = None,
            reasoning: str | None = None,
        ) -> dict[str, Any]:
            from ..config_file import load_cached
            from ..workflows.executor import StageError
            from .services.background_turn import run_background_turn

            run_id = ctx["run_id"]
            # A bot is a project: running the turn in a session with ``project_id = bot.id`` is what
            # gives it the bot's persona/vault (same as ``bot_consult``'s hidden child sessions);
            # its pinned model is applied below. No bot = the default agent, as before.
            project = None
            if bot and bot != "main":
                from ..server.project_store import ProjectStore

                project = await asyncio.to_thread(ProjectStore(sessions._db_path).get, bot)
                if project is None:
                    raise ValueError(f"unknown bot {bot!r}")
            session = sessions.create(
                context=f"Workflow run {run_id}",
                origin={"kind": "workflow", "source": run_id, "run_id": run_id},
                **({"project_id": project.id} if project else {}),
            )
            sid = getattr(session, "id", None) or session["id"]
            sessions.mark_hidden(sid, True)  # never in the chat list; readable by id via GET /sessions/{id}
            # Precedence — model: stage > bot pin > [workflows].default_model > agent default.
            # reasoning: stage > [workflows].reasoning > [agent].background_reasoning (inside the runner).
            wf_cfg = load_cached().workflows
            eff_model = (
                (model or "").strip()
                or (getattr(project, "model", "") or "" if project else "")
                or (wf_cfg.default_model or "").strip()
                or None
            )
            eff_reasoning = (reasoning or "").strip() or (wf_cfg.reasoning or "").strip() or None
            meta: dict[str, Any] = {"session_id": sid, **({"bot": bot} if bot else {})}
            if eff_model:
                meta["model"] = eff_model
            if eff_reasoning:
                meta["reasoning"] = eff_reasoning
            try:
                result = await run_background_turn(
                    session_id=sid,
                    seed_message=goal,
                    agent_=agent,
                    store=sessions,
                    history_override=[],
                    model_id=eff_model,
                    reasoning=eff_reasoning,
                    job_type="workflow",
                    job_label=f"workflow {run_id[:8]}",
                )
            except Exception as e:  # noqa: BLE001 — keep the session id on the failed stage
                raise StageError(f"{type(e).__name__}: {e}", meta) from e
            if result.tool_budget_exhausted or result.limit_reached:
                raise StageError(
                    "truncated: the agent was stopped before it could finish (tool results or iterations "
                    "ran out). Check what it already wrote before retrying.",
                    {**meta, "error_code": "truncated"}, retryable=False)
            return {"text": result.final_reply(), **meta}

        from .. import host_policy
        from ..connections import approval_grants

        async def mcp_call(server: str, tool: str, args: dict[str, Any]) -> str:
            mgr = getattr(app.state, "mcp_manager", None)  # resolved per call: MCP starts after us
            client = getattr(mgr, "_clients", {}).get(server) if mgr is not None else None
            if client is None:
                raise RuntimeError(f"MCP server {server!r} is not connected")
            res = await client.call_tool(tool, args)
            if getattr(res, "is_error", False):
                raise RuntimeError(res.to_text()[:500])
            return res.to_text()

        async def python_run(request: dict[str, Any]) -> dict[str, Any]:
            runner = python_stage.get_runner()  # the worker registers it; resolved per call
            if runner is None:
                raise RuntimeError("python stages need the server sandbox, which is not available here")
            return await runner(request)

        async def on_gate(info: dict[str, Any]) -> None:
            await _notify_gate(sessions, info)

        from ..config_file import load_cached

        svc = WorkflowService(
            store, vault_root, tool_call=tool_call, agent_turn=agent_turn, mcp_call=mcp_call,
            python_run=python_run,
            allowed=lambda: host_policy.feature_allowed("can_workflows"),
            on_gate=on_gate, on_gate_closed=_notice_gate_closed, on_failed=_notice_failed,
            queued=os.environ.get("NEXUS_PLATFORM_EVENT_QUEUE") == "1",
            max_concurrent_runs=load_cached().workflows.max_concurrent_runs,
        )
        set_service(svc)
        approval_grants.set_workflow_auto(svc.auto_approved)
        app.state.workflow_service = svc
        agent._handlers.workflow_service_getter = get_service

        _connect_trigger_declarations(svc)
        _connect_kanban(svc)
        app.state.workflow_vault_task = _connect_vault(svc)
        app.state.workflow_vault_scan = _watch_offline_changes(svc, vault_root)
        # before anything can start a run: what is still RUNNING was cut off by a restart
        if not os.environ.get("NEXUS_PLATFORM_NO_SCHEDULERS"):
            svc.fail_interrupted_runs()
        try:
            svc.start_dispatcher()
        except RuntimeError:  # no running loop (sync/test context): events wait in the outbox
            log.warning("workflow dispatcher not started: no running event loop")
        log.info("workflow service started")
        return svc
    except Exception:  # noqa: BLE001 — never block server boot
        log.exception("workflow service failed to start; workflows disabled")
        return None


def _notice_failed(info: dict[str, Any]) -> None:
    """A run broke: leave it in the master chat (workflows belong to no single bot)."""
    from .services.bot_messages import get_service

    svc = get_service()
    if svc is not None:
        svc.deliver_failure(
            what=info["workflow_name"], reason=info["error"], run_session=info["session_id"],
            project_id=None, dedupe_key=f"failure:workflow:{info['workflow_id']}",
        )


def _notice_gate_closed(run_id: str) -> None:
    from .services.bot_messages import get_service

    svc = get_service()
    if svc is not None:
        svc.resolve(f"gate:{run_id}")


def _notice_gate(info: dict[str, Any]) -> None:
    from .. import i18n
    from .services.bot_messages import get_service

    svc = get_service()
    if svc is not None:
        svc.ask(
            key=f"gate:{info.get('run_id')}",
            title=i18n.t("notices.gate_title", i18n.current_language(), name=info.get("workflow_name", "")),
            prompt=str(info.get("prompt") or ""),
            ref={"form": "gate", "run_id": info.get("run_id"), "workflow_id": info.get("workflow_id"),
                 "stage_id": info.get("stage_id")},
        )


async def _notify_gate(sessions: Any, info: dict[str, Any]) -> None:
    """Tell the user a workflow is waiting for approval (in-app event + push)."""
    from .events import SessionEvent

    _notice_gate(info)

    sessions.publish("__workflows__", SessionEvent(kind="workflow_gate", data={
        "session_id": "__workflows__", **info,
    }))
    try:
        from ..push import apns as push_apns
        from ..push import sender as push_sender

        data = {
            "prompt": f"{info.get('workflow_name', '')}: {info.get('prompt', '')}".strip(": "),
            "request_id": info.get("run_id"),
            "kind": "workflow_gate",
        }
        if push_sender.is_configured():
            await push_sender.fan_out(store=sessions, session_id="__workflows__", request_data=data)
        if push_apns.is_configured():
            await push_apns.fan_out_apns(store=sessions, session_id="__workflows__", request_data=data)
    except Exception:  # noqa: BLE001 — push is best-effort
        log.warning("workflow gate push failed", exc_info=True)


def _connect_trigger_declarations(svc: WorkflowService) -> None:
    """Tell the gateway which Microsoft 365 and Google events our enabled workflows need, so
    its pollers only watch mailboxes/calendars somebody asked for. Best-effort: the gateway
    keeps the last declaration, and it re-checks the real state on every poll."""
    import os

    import httpx

    base = os.environ.get("NEXUS_PLATFORM_GATEWAY_URL", "").strip().rstrip("/")
    token = os.environ.get("NEXUS_INSTANCE_TOKEN", "").strip()
    # one callback for every connector: the service has a single `on_triggers_changed` slot
    sources = [(name, wants) for name, env, wants in (
        ("m365", "NEXUS_PLATFORM_M365", svc.m365_wants),
        ("google", "NEXUS_PLATFORM_GOOGLE", svc.google_wants),
    ) if os.environ.get(env) == "1"]
    if not (base and token and sources):
        return
    state: dict[str, Any] = {"task": None, "again": False}

    async def push() -> None:
        while True:
            state["again"] = False
            for name, wants in sources:
                try:
                    async with httpx.AsyncClient(timeout=10.0) as http:
                        await http.put(f"{base}/internal/{name}/triggers", json={"wants": wants()},
                                       headers={"Authorization": f"Bearer {token}"})
                except Exception:  # noqa: BLE001 — the next change or restart declares again
                    log.warning("%s trigger declaration not delivered", name, exc_info=True)
            if not state["again"]:
                state["task"] = None
                return

    def declare() -> None:
        state["again"] = True  # coalesce bursts of saves into one more push
        if state["task"] is None:
            try:
                state["task"] = asyncio.get_running_loop().create_task(push())
            except RuntimeError:
                state["task"] = None

    svc.on_triggers_changed = declare
    declare()


def _connect_kanban(svc: WorkflowService) -> None:
    """Card events -> outbox, through the extra-listener list (the lane-change
    slot belongs to the server's lane auto-dispatch and is left alone)."""
    from ..vault_kanban import hooks

    def listener(event: str, **info: Any) -> None:
        svc.emit(f"kanban.{event}", info)

    hooks.add_card_listener(listener)


_VAULT_EVENTS = ("vault.updated", "vault.kanban_updated")
_DEBOUNCE_S = 3.0


def _connect_vault(svc: WorkflowService) -> asyncio.Task[None] | None:
    """Vault changes (API writes and external edits via the watcher) -> outbox."""
    from . import event_bus
    from ..workflows.triggers import VAULT_EVENT, ignored_vault_path

    try:
        q = event_bus.subscribe()
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    last: dict[str, float] = {}

    async def pump() -> None:
        try:
            while True:
                ev = await q.get()
                path = str(ev.get("path") or "")
                if ev.get("type") not in _VAULT_EVENTS or ignored_vault_path(path):
                    continue
                now = time.monotonic()
                if now - last.get(path, -1e9) < _DEBOUNCE_S:
                    continue  # the API write and the file watcher both report the same change
                last[path] = now
                if len(last) > 2048:
                    last.clear()
                svc.emit(VAULT_EVENT, {"path": path})
        finally:
            event_bus.unsubscribe(q)

    return loop.create_task(pump())


_ALIVE_KEY = "vault_alive"
_ALIVE_EVERY_S = 5.0
_MAX_CATCH_UP = 1000


def changed_since(root: Path, since: float) -> list[str]:
    """Vault paths modified after ``since`` (deletions cannot be seen this way)."""
    from ..workflows.triggers import ignored_vault_path

    found: list[str] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "_system"]
        for name in files:
            full = Path(folder, name)
            rel = full.relative_to(root).as_posix()
            try:
                if not ignored_vault_path(rel) and not full.is_symlink() and full.stat().st_mtime > since:
                    found.append(rel)
            except OSError:
                continue
    return sorted(found)


def catch_up_vault(svc: WorkflowService, root: Path) -> int:
    """Files changed while this worker was stopped: nobody was watching them."""
    from ..workflows.triggers import VAULT_EVENT

    last = svc.store.get_meta(_ALIVE_KEY)
    started = time.time()
    paths: list[str] = []
    if last and any(t.type == "vault" for _, wf in svc._enabled_workflows() for t in wf.triggers):
        paths = changed_since(root, float(last))
        if len(paths) > _MAX_CATCH_UP:
            log.warning("vault: %d files changed while stopped, only %d raise events", len(paths), _MAX_CATCH_UP)
        for path in paths[:_MAX_CATCH_UP]:
            svc.emit(VAULT_EVENT, {"path": path})
    svc.store.set_meta(_ALIVE_KEY, str(started))
    return min(len(paths), _MAX_CATCH_UP)


def _watch_offline_changes(svc: WorkflowService, vault_root: Callable[[], Path]) -> asyncio.Task[None] | None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    async def watch() -> None:
        try:
            await asyncio.to_thread(catch_up_vault, svc, vault_root())
        except Exception:  # noqa: BLE001 — catching up is best-effort
            log.warning("vault catch-up failed", exc_info=True)
        while True:
            await asyncio.sleep(_ALIVE_EVERY_S)
            svc.store.set_meta(_ALIVE_KEY, str(time.time()))

    return loop.create_task(watch())


async def stop_workflows(app: Any) -> None:
    svc = getattr(app.state, "workflow_service", None)
    if svc is not None:
        await svc.stop_dispatcher()
        if getattr(app.state, "workflow_vault_scan", None) is not None:
            svc.store.set_meta(_ALIVE_KEY, str(time.time()))  # watched until now
    for name in ("workflow_vault_task", "workflow_vault_scan"):
        task = getattr(app.state, name, None)
        if task is not None:
            task.cancel()


def describe_error(exc: Exception) -> str:
    return json.dumps({"ok": False, "error": str(exc)})
