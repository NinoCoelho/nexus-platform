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


# Decide a confirmação do usuário: None = aprovado; texto = resultado final
# da tool (negado, expirado ou "parked" — o loop trata o sentinel do ask_user).
Approver = Callable[[dict[str, Any]], Awaitable[str | None]]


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

    async def _post(client: httpx.AsyncClient, args: dict[str, Any], timeout_ms: int, confirmed: bool) -> httpx.Response:
        body: dict[str, Any] = {"tool": tool, "args": args, "timeout_ms": timeout_ms}
        if confirmed:
            body["confirmed"] = True
        return await client.post(
            f"{gateway_url}/internal/bridge/dispatch",
            headers={"Authorization": f"Bearer {instance_token}"},
            json=body,
        )

    async def _bridge_call(args: dict[str, Any]) -> str:
        timeout_ms = int(args.get("timeout_ms") or _DEFAULT_TIMEOUT_MS)
        # `confirmed` só o worker define (corpo do dispatch), nunca o modelo
        args = {k: v for k, v in args.items() if k != "confirmed"}
        try:
            async with httpx.AsyncClient(timeout=timeout_ms / 1000.0 + 10.0) as client:
                resp = await _post(client, args, timeout_ms, confirmed=False)
                if resp.status_code == 409 and approve is not None:
                    err = _error_of(resp)
                    if err.get("code") == "confirmation_required":
                        verdict = await approve(_confirmation_payload(resp, args))
                        if verdict is not None:
                            return verdict
                        resp = await _post(client, args, timeout_ms, confirmed=True)
        except Exception as exc:  # rede/gateway fora — erro claro pro loop
            return json.dumps({"ok": False, "error": {"code": "bridge_unreachable", "message": str(exc)}})
        if resp.status_code == 200:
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
