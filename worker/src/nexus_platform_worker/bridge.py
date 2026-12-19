# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Local-tool proxy stub — the spec is nexus's, EXECUTION happens on the satellite.

The handler POSTs to the gateway (/internal/bridge/dispatch, auth by ephemeral
instance token); the relay hub routes to the connected satellite. Without a
satellite ⇒ device_offline comes back as a tool result (the nexus loop
decides what to do) — never a raw exception to the LLM.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

_DEFAULT_TIMEOUT_MS = 600_000


# Decides the user's confirmation: None = run on the server; APPROVE_WAIT =
# wait for the computer (park, as always); any other text = the tool's final
# result (denied, expired or "parked" — the loop handles the ask_user sentinel).
APPROVE_WAIT = "__wait_for_device__"
Approver = Callable[[dict[str, Any]], Awaitable[str | None]]


def _session_id() -> str:
    """Session of the turn in progress (core contextvar); "" outside a turn."""
    try:
        from platform_core.agent.context import CURRENT_SESSION_ID

        return str(CURRENT_SESSION_ID.get() or "")
    except Exception:
        return ""


def _bot_identity() -> dict[str, str] | None:
    """Bot that owns the session in progress: ``{id, name, color}``, for the desktop cursor.

    A session without a project = the coordinator's (master) chat. Best-effort: no store/session ⇒ None
    (the satellite uses a neutral cursor). Goes in the dispatch BODY, never in ``args`` (model).
    """
    sid = _session_id()
    if not sid:
        return None
    try:
        from platform_core.home import sessions_db
        from platform_core.server.project_store import ProjectStore

        proj = ProjectStore(sessions_db()).get_project_for_session(sid)
    except Exception:
        return None
    if proj is None:
        return {"id": "main", "name": "Main", "color": ""}
    return {"id": str(proj.id), "name": str(proj.name or "Bot"), "color": str(proj.color or "")}


def _wants_stream() -> bool:
    """Partial streaming only when there is somewhere to send it (the core app turned on the sink)."""
    try:
        from platform_core.agent import tool_progress

        return tool_progress.has_sink() and bool(_session_id())
    except Exception:
        return False


async def _post_streaming(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], body: dict[str, Any]
) -> httpx.Response:
    """POST with `stream: true`: relays `tool_progress` live and returns the
    final result as an ordinary Response (the rest of the proxy does not change).

    Responses that are not NDJSON (409 confirmation, 413 quota, errors) come
    as normal JSON and are returned intact.
    """
    import base64

    from platform_core.agent import tool_progress

    sid = _session_id()
    async with client.stream("POST", url, headers=headers, json=body) as resp:
        if "ndjson" not in resp.headers.get("content-type", ""):
            await resp.aread()
            return httpx.Response(resp.status_code, content=resp.content, headers=resp.headers)
        final: dict[str, Any] | None = None
        async for line in resp.aiter_lines():
            if not line.strip():
                continue
            try:
                frame = json.loads(line)
            except ValueError:
                continue
            kind = frame.get("type")
            if kind == "tool_progress":
                try:
                    text = base64.b64decode(frame.get("chunk_b64") or "").decode("utf-8", "replace")
                except Exception:
                    continue
                tool_progress.emit(
                    sid,
                    {"tool": "terminal", "seq": frame.get("seq"),
                     "stream": frame.get("stream"), "text": text[:8000]},
                )
            elif kind == "tool_result":
                final = frame
    if final is None:  # gateway died mid-stream
        return httpx.Response(
            502,
            json={"error": {"code": "stream_interrupted",
                            "message": "the connection to the gateway dropped during the command"}},
        )
    return httpx.Response(int(final.get("status") or 200), json=final.get("body"))


def _annotate_destination(text: str, last: dict[str, str], sid: str) -> str:
    """Destination is part of the operation: marks where the result came from and, if it changed
    relative to the previous command of the conversation, warns the model — no
    `cd`/env/background process "vanishing" without explanation."""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not isinstance(data, dict) or not data.get("ok"):
        return text
    result = data.get("result")
    if not isinstance(result, dict):
        return text
    executed = result.get("executed_on")
    kind = executed.get("kind") if isinstance(executed, dict) else "device"
    if not isinstance(executed, dict):
        result["executed_on"] = {"kind": "device"}
    # multi-satellite: switching computers is also a destination change
    alias = executed.get("alias") if isinstance(executed, dict) else None
    place = f"{kind}:{alias}" if alias else kind
    prev = last.get(sid)
    last[sid] = place
    if prev and prev != place:
        where = (
            "the SERVER SANDBOX (without the files, programs and network of the user's computer; "
            "only /workspace is writable)"
            if kind == "server"
            else f"the user's COMPUTER{f' {alias!r}' if alias else ''}"
        )
        data["destination_changed"] = {
            "from": prev,
            "to": place,
            "note": f"This command ran on {where}. The directory, variables and "
            "processes of the previous execution do not exist here.",
        }
    return json.dumps(data, ensure_ascii=False)


def make_bridge_proxy(
    gateway_url: str,
    instance_token: str,
    tool: str,
    approve: Approver | None = None,
) -> Any:
    """Returns an async handler compatible with _SimpleToolHandler.

    ``approve`` is only used when the gateway answers 409
    ``confirmation_required`` (terminal on the server, no satellite): the worker
    asks the user in the chat and resends with ``confirmed=true`` in the BODY of the
    dispatch — never in ``args``, which the model controls.
    """
    last_destination: dict[str, str] = {}

    async def _post(
        client: httpx.AsyncClient,
        args: dict[str, Any],
        timeout_ms: int,
        *,
        confirmed: bool = False,
        park: bool = False,
    ) -> httpx.Response:
        body: dict[str, Any] = {"tool": tool, "args": args, "timeout_ms": timeout_ms}
        if confirmed:
            body["confirmed"] = True
        if park:
            body["on_offline"] = "park"
        if tool in ("desktop_observe", "desktop_act"):
            bot = _bot_identity()
            if bot:
                body["bot"] = bot
        if tool == "terminal" and _wants_stream():
            body["stream"] = True
        if tool == "terminal":
            # active skill of the session (`runs_on`): the gateway only uses it to decide
            # the destination without asking; it never comes from `args` (model).
            try:
                from platform_core.skills import active as active_skill

                runs_on = active_skill.runs_on(_session_id())
            except Exception:
                runs_on = None
            if runs_on:
                body["skill_runs_on"] = runs_on
        url = f"{gateway_url}/internal/bridge/dispatch"
        headers = {"Authorization": f"Bearer {instance_token}"}
        if not body.get("stream"):
            return await client.post(url, headers=headers, json=body)
        return await _post_streaming(client, url, headers, body)

    async def _bridge_call(args: dict[str, Any]) -> str:
        timeout_ms = int(args.get("timeout_ms") or _DEFAULT_TIMEOUT_MS)
        # `confirmed` is set only by the worker (dispatch body), never by the model
        args = {k: v for k, v in args.items() if k != "confirmed"}
        try:
            async with httpx.AsyncClient(timeout=timeout_ms / 1000.0 + 10.0) as client:
                resp = await _post(client, args, timeout_ms)
                if resp.status_code == 409 and approve is not None:
                    err = _error_of(resp)
                    if err.get("code") == "confirmation_required":
                        verdict = await approve(_confirmation_payload(resp, args))
                        if verdict == APPROVE_WAIT:
                            resp = await _post(client, args, timeout_ms, park=True)
                        elif verdict is not None:
                            return verdict
                        else:
                            resp = await _post(client, args, timeout_ms, confirmed=True)
        except Exception as exc:  # network/gateway down — clear error for the loop
            return json.dumps({"ok": False, "error": {"code": "bridge_unreachable", "message": str(exc)}})
        if resp.status_code == 200:
            if tool == "terminal":
                return _annotate_destination(resp.text, last_destination, _session_id())
            return resp.text
        # device_offline / timeout / protocol_mismatch etc. — error text
        return json.dumps({"ok": False, "error": _error_of(resp)})

    return _bridge_call


def _confirmation_payload(resp: httpx.Response, args: dict[str, Any]) -> dict[str, Any]:
    try:
        err = resp.json().get("error") or {}
    except Exception:
        err = {}
    return {
        "notice": err.get("message") or "",
        "destination": err.get("destination") or "server",
        "command": err.get("command") or str(args.get("command") or ""),
        "cwd": err.get("cwd") or "",
        "options": err.get("options") or ["server", "cancel"],
        "device_name": err.get("device_name"),
        "notice_code": err.get("notice_code"),
        "job_minutes": err.get("job_minutes"),
    }


def _error_of(resp: httpx.Response) -> dict[str, Any]:
    try:
        body = resp.json()
        err = body.get("error") or {}
        return {
            "code": err.get("code") or f"http_{resp.status_code}",
            "message": err.get("message") or resp.text[:300],
        }
    except Exception:
        return {"code": f"http_{resp.status_code}", "message": resp.text[:300]}
