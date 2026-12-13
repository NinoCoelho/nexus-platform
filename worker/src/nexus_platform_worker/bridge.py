"""Proxy stub de tool local — o spec é do nexus, a EXECUÇÃO é no satélite.

O handler POSTa no gateway (/internal/bridge/dispatch, auth por token
efêmero de instância); o relay hub roteia ao satélite conectado. Sem
satélite ⇒ device_offline volta como resultado de tool (o loop do nexus
decide o que fazer) — nunca exceção crua pro LLM.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

_DEFAULT_TIMEOUT_MS = 600_000


def make_bridge_proxy(gateway_url: str, instance_token: str, tool: str) -> Any:
    """Retorna um handler async compatível com _SimpleToolHandler."""

    async def _bridge_call(args: dict[str, Any]) -> str:
        timeout_ms = int(args.get("timeout_ms") or _DEFAULT_TIMEOUT_MS)
        try:
            async with httpx.AsyncClient(timeout=timeout_ms / 1000.0 + 10.0) as client:
                resp = await client.post(
                    f"{gateway_url}/internal/bridge/dispatch",
                    headers={"Authorization": f"Bearer {instance_token}"},
                    json={"tool": tool, "args": args, "timeout_ms": timeout_ms},
                )
        except Exception as exc:  # rede/gateway fora — erro claro pro loop
            return json.dumps({"ok": False, "error": {"code": "bridge_unreachable", "message": str(exc)}})
        if resp.status_code == 200:
            return resp.text
        # device_offline / timeout / protocol_mismatch etc. — texto do erro
        return json.dumps({"ok": False, "error": _error_of(resp)})

    return _bridge_call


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
