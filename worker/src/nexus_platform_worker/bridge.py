# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Proxy stub de tool local — o spec é do nexus, a EXECUÇÃO é no satélite.

O handler POSTa no gateway (/internal/bridge/dispatch, auth por token
efêmero de instância); o relay hub roteia ao satélite conectado. Sem
satélite ⇒ device_offline volta como resultado de tool (o loop do nexus
decide o que fazer) — nunca exceção crua pro LLM.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

_DEFAULT_TIMEOUT_MS = 600_000


# Decide a confirmação do usuário: None = rodar no servidor; APPROVE_WAIT =
# esperar o computador (park, como sempre); outro texto = resultado final da
# tool (negado, expirado ou "parked" — o loop trata o sentinel do ask_user).
APPROVE_WAIT = "__wait_for_device__"
Approver = Callable[[dict[str, Any]], Awaitable[str | None]]


def _session_id() -> str:
    """Sessão do turno em curso (contextvar do core); "" fora de um turno."""
    try:
        from platform_core.agent.context import CURRENT_SESSION_ID

        return str(CURRENT_SESSION_ID.get() or "")
    except Exception:
        return ""


def _bot_identity() -> dict[str, str] | None:
    """Bot dono da sessão em curso: ``{id, name, color}``, para o cursor do desktop.

    Sessão sem projeto = chat do coordenador (master). Best-effort: sem store/sessão ⇒ None
    (o satélite usa um cursor neutro). Vai no CORPO do dispatch, nunca em ``args`` (modelo).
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
    """Streaming parcial só quando há para onde mandar (app do core ligou o sink)."""
    try:
        from platform_core.agent import tool_progress

        return tool_progress.has_sink() and bool(_session_id())
    except Exception:
        return False


async def _post_streaming(
    client: httpx.AsyncClient, url: str, headers: dict[str, str], body: dict[str, Any]
) -> httpx.Response:
    """POST com `stream: true`: repassa `tool_progress` ao vivo e devolve o
    resultado final como uma Response comum (o resto do proxy não muda).

    Respostas que não são NDJSON (409 de confirmação, 413 de cota, erros) vêm
    como JSON normal e são devolvidas intactas.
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
    if final is None:  # gateway caiu no meio do stream
        return httpx.Response(
            502,
            json={"error": {"code": "stream_interrupted",
                            "message": "the connection to the gateway dropped during the command"}},
        )
    return httpx.Response(int(final.get("status") or 200), json=final.get("body"))


def _annotate_destination(text: str, last: dict[str, str], sid: str) -> str:
    """Destino é parte da operação: marca de onde veio o resultado e, se mudou
    em relação ao comando anterior da conversa, avisa o modelo — nada de
    `cd`/env/processo de fundo "sumindo" sem explicação."""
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
    # multi-satélite: trocar de computador também é mudança de destino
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
    """Retorna um handler async compatível com _SimpleToolHandler.

    ``approve`` só é usado quando o gateway responde 409
    ``confirmation_required`` (terminal no servidor, sem satélite): o worker
    pergunta ao usuário no chat e reenvia com ``confirmed=true`` no CORPO do
    dispatch — nunca em ``args``, que o modelo controla.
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
            # skill ativa da sessão (`runs_on`): o gateway só a usa para decidir
            # o destino sem perguntar; nunca vem de `args` (modelo).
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
        # `confirmed` só o worker define (corpo do dispatch), nunca o modelo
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
        except Exception as exc:  # rede/gateway fora — erro claro pro loop
            return json.dumps({"ok": False, "error": {"code": "bridge_unreachable", "message": str(exc)}})
        if resp.status_code == 200:
            if tool == "terminal":
                return _annotate_destination(resp.text, last_destination, _session_id())
            return resp.text
        # device_offline / timeout / protocol_mismatch etc. — texto do erro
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
