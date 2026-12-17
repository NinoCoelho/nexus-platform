"""Late-bound wiring of the workflow service into the running server.

Kept out of ``app_lifespan`` so the lifespan only gains a one-line call. The
service needs the agent (tool registry + turns) and the session store, which
only exist once the app is built.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from ..home import root as home_root
from ..home import vault_root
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

        async def agent_turn(goal: str, ctx: dict[str, Any]) -> str:
            from .services.background_turn import run_background_turn

            run_id = ctx["run_id"]
            session = sessions.create(
                context=f"Workflow run {run_id}",
                origin={"kind": "workflow", "source": run_id, "run_id": run_id},
            )
            sid = getattr(session, "id", None) or session["id"]
            result = await run_background_turn(
                session_id=sid,
                seed_message=goal,
                agent_=agent,
                store=sessions,
                history_override=[],
                job_type="workflow",
                job_label=f"workflow {run_id[:8]}",
            )
            return result.final_reply

        from .. import host_policy

        svc = WorkflowService(
            store, vault_root, tool_call=tool_call, agent_turn=agent_turn,
            allowed=lambda: host_policy.feature_allowed("can_workflows"),
        )
        set_service(svc)
        app.state.workflow_service = svc
        agent._handlers.workflow_service_getter = get_service

        log.info("workflow service started")
        return svc
    except Exception:  # noqa: BLE001 — never block server boot
        log.exception("workflow service failed to start; workflows disabled")
        return None


def describe_error(exc: Exception) -> str:
    return json.dumps({"ok": False, "error": str(exc)})
