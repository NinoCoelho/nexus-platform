# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..agent.context import CURRENT_SESSION_ID, SUBAGENT_DEPTH
from ..agent.loop import Agent
from .events import SessionEvent

log = logging.getLogger(__name__)


def _truncate_preview(val: Any, limit: int = 200) -> str:
    s = str(val) if val is not None else ""
    return s[:limit] + ("\u2026" if len(s) > limit else "")


def create_subagent_runner(
    *,
    agent: Agent,
    sessions: Any,
    job_tracker: Any,
    publish_job_event: Any,
):
    async def _run_one_subagent(
        task: dict[str, Any],
        *,
        parent_session_id: str,
        depth: int,
        task_index: int,
        total_tasks: int,
    ) -> dict[str, Any]:
        task_name = task.get("name") or f"Task {task_index + 1}"
        prompt = task.get("prompt") or ""
        model_id = task.get("model_id") or None
        sub = Agent(
            provider=agent._nexus_provider,
            registry=agent._registry,
            provider_registry=agent._provider_registry,
            nexus_cfg=agent._nexus_cfg,
            home=agent._home,
            permissions=agent._permissions,
        )
        parent_store = sessions
        sub._sessions = parent_store
        child = parent_store.create_child(parent_session_id=parent_session_id, hidden=True)
        child_id = child.id

        try:
            shown_model = model_id or getattr(agent._nexus_cfg.agent, "default_model", None) or ""
        except Exception:
            shown_model = model_id or ""
        job_id = job_tracker.start(
            type="subagent",
            label=task_name,
            session_id=parent_session_id,
            extra={
                "child_session_id": child_id, "index": task_index, "total": total_tasks,
                "model": shown_model, "prompt": _truncate_preview(prompt, 1500),
            },
            publish_fn=publish_job_event,
        )

        parent_store.publish(
            parent_session_id,
            SessionEvent(
                kind="subagent_start",
                data={"name": task_name, "index": task_index, "total": total_tasks, "child_session_id": child_id},
            ),
        )

        depth_token = SUBAGENT_DEPTH.set(depth + 1)
        sid_token = CURRENT_SESSION_ID.set(child_id)
        final_text = ""
        final_messages: Any = None
        error: str | None = None
        try:
            try:
                async for event in sub.run_turn_stream(
                    prompt,
                    history=[],
                    session_id=child_id,
                    model_id=model_id,
                ):
                    etype = event.get("type")
                    if etype == "delta":
                        chunk = event.get("text", "") or ""
                        final_text += chunk
                        parent_store.publish(
                            parent_session_id,
                            SessionEvent(
                                kind="subagent_delta",
                                data={"child_session_id": child_id, "text": chunk},
                            ),
                        )
                    elif etype in ("tool_exec_start", "tool_exec_result"):
                        tool_data: dict[str, Any] = {"child_session_id": child_id}
                        if etype == "tool_exec_start":
                            tool_data["name"] = event.get("name", "")
                            tool_data["args_preview"] = _truncate_preview(event.get("args"))
                            tool_data["status"] = "pending"
                            if event.get("call_id"):
                                tool_data["call_id"] = event["call_id"]
                        else:
                            tool_data["name"] = event.get("name", "")
                            tool_data["result_preview"] = _truncate_preview(event.get("result_preview"))
                            if event.get("result") is not None:
                                tool_data["result"] = event["result"]
                            tool_data["status"] = "done"
                        parent_store.publish(
                            parent_session_id,
                            SessionEvent(kind="subagent_tool", data=tool_data),
                        )
                        if etype == "done":
                            final_messages = event.get("messages")
                    elif etype == "done":
                        final_messages = event.get("messages")
                    elif etype == "error":
                        error = str(event.get("message") or "subagent error")
                        parent_store.publish(
                            parent_session_id,
                            SessionEvent(
                                kind="subagent_done",
                                data={"child_session_id": child_id, "error": error},
                            ),
                        )
            except Exception as exc:
                log.exception("subagent run crashed (child=%s)", child_id)
                error = f"subagent crashed: {exc!r}"
        finally:
            CURRENT_SESSION_ID.reset(sid_token)
            SUBAGENT_DEPTH.reset(depth_token)
            if final_messages is not None:
                try:
                    parent_store.replace_history(child_id, final_messages)
                except Exception:
                    log.exception("subagent: persist final history failed (child=%s)", child_id)
            job_tracker.done(job_id, publish_fn=publish_job_event)
            if error is None:
                parent_store.publish(
                    parent_session_id,
                    SessionEvent(
                        kind="subagent_done",
                        data={"child_session_id": child_id, "result_preview": final_text[:200]},
                    ),
                )
        return {"session_id": child_id, "result": final_text, "error": error}

    async def _subagent_runner(
        tasks: list[dict[str, Any]],
        *,
        parent_session_id: str,
        depth: int,
    ) -> list[dict[str, Any]]:
        total = len(tasks)
        return await asyncio.gather(*[
            _run_one_subagent(
                t,
                parent_session_id=parent_session_id,
                depth=depth,
                task_index=i,
                total_tasks=total,
            )
            for i, t in enumerate(tasks)
        ])

    return _subagent_runner


# Tools a consulted bot never gets: HITL belongs to the chat owner, and a
# consulted bot must not fan out into further consults / dispatches / admin.
CONSULT_DENIED_TOOLS: frozenset[str] = frozenset({
    "ask_user", "bot_consult", "session_dispatch", "bot_config", "teams",
    "spawn_subagents",
})


def _registry_tool_names(registry: Any) -> set[str]:
    handlers = getattr(registry, "_handlers", None)
    if isinstance(handlers, dict):
        return set(handlers)
    try:
        return {s.name for s in registry.specs()}
    except Exception:
        return set()


def create_bot_consult_runner(
    *,
    agent: Agent,
    sessions: Any,
    job_tracker: Any,
    publish_job_event: Any,
):
    """Runner behind the ``bot_consult`` tool: one round of the chat owner
    talking to another bot. The consulted bot runs a full agent loop (its
    persona, vault and tools) in a hidden child session with
    ``project_id = bot.id``; rounds on the same child continue its history.
    Progress is published on the *parent* session bus as ``bot_dialog``
    events so the UI can render the group conversation live."""
    from ..agent.context import ALLOWED_TOOLS, CONSULT_GUEST

    async def _consult(
        *,
        parent_session_id: str,
        bot: dict[str, Any],
        project_id: str | None,
        guest_coordinator: bool,
        message: str,
        consult_id: str,
        child_session_id: str | None,
        history: list[Any] | None,
    ) -> dict[str, Any]:
        def emit(phase: str, **extra: Any) -> None:
            data = {
                "type": "bot_dialog",
                "consult_id": consult_id,
                "child_session_id": child_session_id,
                "bot": bot,
                "phase": phase,
                **extra,
            }
            try:
                sessions.publish(parent_session_id, SessionEvent(kind="bot_dialog", data=data))
            except Exception:
                log.debug("bot_dialog publish failed", exc_info=True)

        if child_session_id is None:
            child = sessions.create_child(
                parent_session_id=parent_session_id,
                hidden=True,
                project_id=project_id,
                title=f"@{bot.get('handle', '')} · consulta",
            )
            child_session_id = child.id
            history = []
        elif history is None:
            try:
                existing = sessions.get(child_session_id)
                history = list(existing.history) if existing else []
            except Exception:
                history = []

        emit("ask", text=message)

        sub = Agent(
            provider=agent._nexus_provider,
            registry=agent._registry,
            provider_registry=agent._provider_registry,
            nexus_cfg=agent._nexus_cfg,
            home=agent._home,
            permissions=agent._permissions,
        )
        sub._sessions = sessions

        parent_allowed = ALLOWED_TOOLS.get(None)
        base = set(parent_allowed) if parent_allowed is not None else _registry_tool_names(agent._registry)
        allowed = frozenset(base - CONSULT_DENIED_TOOLS)

        job_id = job_tracker.start(
            type="subagent",
            label=f"@{bot.get('handle', '')}",
            session_id=parent_session_id,
            extra={"child_session_id": child_session_id, "prompt": _truncate_preview(message, 1500)},
            publish_fn=publish_job_event,
        )

        depth_token = SUBAGENT_DEPTH.set(SUBAGENT_DEPTH.get() + 1)
        sid_token = CURRENT_SESSION_ID.set(child_session_id)
        allowed_token = ALLOWED_TOOLS.set(allowed)
        guest_token = CONSULT_GUEST.set(bool(guest_coordinator))
        reply = ""
        final_messages: Any = None
        error: str | None = None
        try:
            try:
                async for event in sub.run_turn_stream(
                    message,
                    history=list(history or []),
                    session_id=child_session_id,
                ):
                    etype = event.get("type")
                    if etype == "delta":
                        chunk = event.get("text", "") or ""
                        reply += chunk
                        if chunk:
                            emit("delta", text=chunk)
                    elif etype == "tool_exec_start":
                        emit("tool", tool={
                            "name": event.get("name", ""),
                            "status": "running",
                            "call_id": event.get("call_id"),
                        })
                    elif etype == "tool_exec_result":
                        emit("tool", tool={
                            "name": event.get("name", ""),
                            "status": "done",
                            "call_id": event.get("call_id"),
                        })
                    elif etype == "done":
                        final_messages = event.get("messages")
                        if not reply and event.get("reply"):
                            reply = str(event.get("reply") or "")
                    elif etype == "error":
                        error = str(event.get("message") or event.get("detail") or "consult error")
            except Exception as exc:
                log.exception("bot consult crashed (child=%s)", child_session_id)
                error = f"consult crashed: {exc!r}"
        finally:
            CONSULT_GUEST.reset(guest_token)
            ALLOWED_TOOLS.reset(allowed_token)
            CURRENT_SESSION_ID.reset(sid_token)
            SUBAGENT_DEPTH.reset(depth_token)
            if final_messages is not None:
                try:
                    sessions.replace_history(child_session_id, final_messages)
                except Exception:
                    log.exception("bot consult: persist history failed (child=%s)", child_session_id)
            try:
                job_tracker.done(job_id, publish_fn=publish_job_event)
            except Exception:
                pass
            if error is not None:
                emit("error", error=error)
            else:
                emit("done", text=reply)
        return {
            "child_session_id": child_session_id,
            "reply": reply,
            "messages": final_messages,
            "error": error,
        }

    return _consult
