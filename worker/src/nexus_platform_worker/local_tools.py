"""Ferramentas cujo recurso vive na máquina do usuário — AUSÊNCIA FÍSICA no
worker do servidor (invariante nº 1 / docs/tools-classification.md).

O worker chama :func:`strip_machine_tools` no registry construído, ANTES de
qualquer turno: cada tool desta lista é removida. Segurança por ausência
física — não por permissão em runtime. `ask_user` fica (HITL de servidor via
gateway).

Quando o deployment liga ``bridge_tools``, a tool removida volta como **proxy
stub**: o spec é o original (o LLM vê a tool normal), a execução é despachada
ao satélite pelo gateway. Nada deste processo executa a tool.

Nota de contrato: ``registry.specs()`` é **filtrado** pela descoberta
progressiva de tools (só o core vai no schema do turno). A enumeração tem de
usar os handlers registrados — iterar ``specs()`` deixaria ``browser``,
``page``, ``site_credentials`` e ``agent_delegate`` (todas escondidas)
**executáveis** no servidor, que é exatamente o que a invariante proíbe.
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

LOCAL_TOOLS = frozenset(
    {
        "terminal",
        "browser",
        "page",
        "site_credentials",
        "agent_delegate",
        "delegate_status",
        "acp_call",
    }
)


def _registered_specs(registry: Any) -> dict[str, Any]:
    """Todo handler registrado, inclusive os escondidos pela descoberta."""
    handlers = getattr(registry, "_handlers", None)
    if isinstance(handlers, dict) and handlers:
        return {name: handler.tool for name, handler in handlers.items()}
    return {spec.name: spec for spec in registry.specs()}


def strip_machine_tools(
    registry: Any,
    *,
    bridge_tools: set[str],
    gateway_url: str,
    instance_token: str,
) -> tuple[list[str], list[str]]:
    """Remove machine tools from ``registry``; bridge the requested ones.

    Returns ``(removed, bridged)`` — names actually stripped and names
    re-registered as proxy stubs. Bridging keeps the original spec and swaps
    the handler, so schemas stay identical while execution leaves the process.

    Removal is **fail-closed**: a machine tool that survives the unregister
    aborts the worker (invariante nº 1 — never boot with local execution
    reachable). Bridging is best-effort: a stub that fails to register leaves
    the tool absent, which is safe (the agent gets "unknown tool").
    """
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler

    from .bridge import make_bridge_proxy

    specs = _registered_specs(registry)
    removed: list[str] = []
    bridged: list[str] = []
    for name in sorted(specs):
        if name not in LOCAL_TOOLS:
            continue
        registry.unregister(name)
        if registry.has(name):  # pragma: no cover — registry contract violated
            raise RuntimeError(
                f"invariante nº 1: não foi possível remover a tool de máquina {name!r}"
            )
        removed.append(name)
        if name in bridge_tools and gateway_url:
            try:
                approve = make_chat_approver(registry) if name == "terminal" else None
                registry.register(
                    _SimpleToolHandler(
                        specs[name],
                        make_bridge_proxy(gateway_url, instance_token, name, approve),
                    )
                )
                bridged.append(name)
            except Exception:  # bridge é best-effort — ausente é seguro
                log.exception("bridge: falha ao registrar proxy stub de %s", name)
    return removed, bridged


def make_chat_approver(registry: Any) -> Any:
    """Confirmação no chat para o terminal que roda no SERVIDOR.

    Reusa o ``ask_user`` (HITL do worker: card no chat, park, YOLO). O prompt
    nomeia o destino explicitamente. Retorna ``None`` quando aprovado; senão o
    texto final da tool (recusa/expiração ou o sentinel de "parked", que o
    loop sabe tratar).
    """
    import json as _json

    async def _approve(info: dict[str, Any]) -> str | None:
        handler = getattr(registry, "_handlers", {}).get("ask_user")
        if handler is None:
            return _json.dumps(
                {"ok": False, "error": {"code": "approval_unavailable",
                 "message": "sem canal de confirmação — o comando não foi executado"}}
            )
        prompt = (
            f"{info.get('notice', '')}\n\n"
            f"    {info.get('command', '')}\n\n"
            f"Diretório no sandbox: {info.get('cwd', '')}\n\n"
            "Executar este comando?"
        )
        result = await handler.invoke({"prompt": prompt, "kind": "confirm"})
        text = getattr(result, "text", str(result))
        try:
            data = _json.loads(text)
        except ValueError:
            return text  # sentinel "parked": o loop encerra o turno e retoma depois
        if data.get("ok") and data.get("answer") == "yes":
            return None
        why = "tempo esgotado" if data.get("timed_out") else "recusado pelo usuário"
        return _json.dumps(
            {"ok": False, "error": {"code": "denied", "message": f"comando não executado ({why})"}}
        )

    return _approve


SOCKET_TOOL_DESCRIPTION = (
    "Abre UMA conexão TCP/UDP a partir do servidor, envia dados e devolve a resposta "
    "(ex.: consultas MX). Só destinos na allowlist do seu grupo; o gateway aplica "
    "as permissões e audita cada chamada."
)


def register_socket_tool(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    """Registra o stub proxy ``socket`` (execução SEMPRE no gateway).

    Chamado só quando o spawn trouxe ``NEXUS_PLATFORM_SOCKET=1`` (grupo liberado).
    Best-effort: falhar deixa a tool ausente, o que é seguro.
    """
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
    from platform_core.agent.llm import ToolSpec

    from .bridge import make_bridge_proxy

    if not gateway_url or registry.has("socket"):
        return False
    spec = ToolSpec(
        name="socket",
        description=SOCKET_TOOL_DESCRIPTION,
        parameters={
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "Host ou IP de destino."},
                "port": {"type": "integer"},
                "protocol": {"type": "string", "enum": ["tcp", "udp"], "default": "tcp"},
                "send": {"type": "string", "description": "Texto a enviar (opcional)."},
                "send_base64": {"type": "string", "description": "Bytes a enviar, em base64."},
                "until": {"type": "string", "description": "Para de ler ao ver este texto."},
                "read_bytes": {"type": "integer", "description": "Máximo a ler."},
                "timeout_s": {"type": "number"},
                "tls": {"type": "boolean", "description": "TLS direto (só tcp)."},
            },
            "required": ["host", "port"],
        },
    )
    try:
        registry.register(
            _SimpleToolHandler(spec, make_bridge_proxy(gateway_url, instance_token, "socket"))
        )
    except Exception:
        log.exception("bridge: falha ao registrar o stub de socket")
        return False
    return True
