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


# Rótulos do card de destino, no idioma do usuário (catálogo ``terminal.*`` do
# core). As constantes abaixo são o texto pt-BR, mantido por compatibilidade.
CHOICE_SERVER = "Rodar no servidor (sandbox)"
CHOICE_SERVER_ALWAYS = "Rodar no servidor e não perguntar de novo nesta conversa"
CHOICE_WAIT = "Esperar meu computador voltar"
CHOICE_CANCEL = "Cancelar"


def _labels(lang: str) -> dict[str, str]:
    from platform_core.i18n import t

    return {
        k: t(f"terminal.choice_{k}", lang)
        for k in ("server", "server_always", "wait", "cancel")
    }


def make_chat_approver(registry: Any) -> Any:
    """Escolha do destino no chat para o terminal SEM satélite conectado.

    Reusa o ``ask_user`` (HITL do worker: card no chat, park, YOLO) em modo
    ``choice``. O prompt nomeia o destino. Retorna ``None`` = rodar no
    servidor, ``APPROVE_WAIT`` = esperar o computador (fila de pendências),
    ou o texto final da tool (cancelado/expirado, ou o sentinel de "parked",
    que o loop sabe tratar). "Não perguntar de novo" vale só para a conversa
    (e para o tempo de vida deste worker) — nunca vira padrão do usuário.
    """
    import json as _json

    from platform_core.i18n import current_language, t

    from .bridge import APPROVE_WAIT, _session_id

    always_server: set[str] = set()

    def _final(code: str, message: str) -> str:
        return _json.dumps({"ok": False, "error": {"code": code, "message": message}})

    def _notice(info: dict[str, Any], lang: str) -> str:
        """Aviso de destino no idioma do usuário; sem código (gateway antigo), o texto do gateway."""
        code = info.get("notice_code")
        if code not in ("server_sandbox", "server_offline", "server_job"):
            return str(info.get("notice", ""))
        text = t("terminal.notice_sandbox", lang)
        if code == "server_offline":
            name = info.get("device_name") or t("terminal.device_default", lang)
            text = t("terminal.notice_offline", lang, device=name) + " " + text
        elif code == "server_job":
            text += " " + t("terminal.notice_job", lang, minutes=info.get("job_minutes") or 0)
        return text

    async def _approve(info: dict[str, Any]) -> str | None:
        sid = _session_id()
        if sid and sid in always_server:
            return None
        lang = current_language()
        handler = getattr(registry, "_handlers", {}).get("ask_user")
        if handler is None:
            return _final("approval_unavailable", t("terminal.no_channel", lang))
        options = info.get("options") or ["server", "cancel"]
        lb = _labels(lang)
        choices = [lb["server"], lb["server_always"]]
        if "wait" in options:
            choices.append(lb["wait"])
        choices.append(lb["cancel"])
        prompt = (
            f"{_notice(info, lang)}\n\n"
            f"    {info.get('command', '')}\n\n"
            f"{t('terminal.prompt_cwd', lang, cwd=info.get('cwd', ''))}\n\n"
            f"{t('terminal.prompt_where', lang)}"
        )
        result = await handler.invoke({"prompt": prompt, "kind": "choice", "choices": choices})
        text = getattr(result, "text", str(result))
        try:
            data = _json.loads(text)
        except ValueError:
            return text  # sentinel "parked": o loop encerra o turno e retoma depois
        answer = data.get("answer") if data.get("ok") else None
        if answer == lb["server"]:
            return None
        if answer == lb["server_always"]:
            if sid:
                always_server.add(sid)
            return None
        if answer == lb["wait"]:
            return APPROVE_WAIT
        why = t("terminal.why_timeout" if data.get("timed_out") else "terminal.why_cancelled", lang)
        return _final("denied", t("terminal.denied", lang, why=why))

    return _approve


SOCKET_TOOL_DESCRIPTION = (
    "Abre UMA conexão TCP/UDP a partir do servidor, envia dados e devolve a resposta. "
    "Consulta DNS (MX, A, TXT…): passe dns={name, type} e receba os registros já "
    "decodificados — não monte pacotes. Teste de porta (\"ping TCP\"): connect_only=true "
    "devolve duration_ms. Ping ICMP real: ping={count, timeout_s} (só IPv4, máx. 10) com host; devolve perda e min/avg/max. Diálogo em UMA conexão (ex.: SMTP EHLO→MAIL FROM→RCPT TO): dialog={steps:[{send,until_regex|until,starttls}]}; o 1º passo sem send lê o banner; para respostas SMTP multilinha use until_regex '^\\d{3} '; DATA/BDAT é bloqueado em portas SMTP. Só destinos na allowlist do seu grupo; "
    "o gateway aplica as permissões e audita cada chamada."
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
                "host": {"type": "string", "description": "Host ou IP de destino (com dns: resolvedor, padrão 8.8.8.8)."},
                "port": {"type": "integer", "description": "Porta (com dns: padrão 53)."},
                "dns": {
                    "type": "object",
                    "description": "Consulta DNS pronta: o servidor monta e decodifica o pacote.",
                    "properties": {
                        "name": {"type": "string", "description": "Ex.: adimax.com.br"},
                        "type": {"type": "string", "description": "MX (padrão), A, AAAA, TXT, NS, CNAME, PTR, SOA, SRV."},
                    },
                    "required": ["name"],
                },
                "ping": {
                    "type": "object",
                    "description": "Ping ICMP (IPv4): precisa só de host; port é ignorada.",
                    "properties": {
                        "count": {"type": "integer", "description": "1-10 (padrão 4)."},
                        "timeout_s": {"type": "number", "description": "Espera por resposta (máx 5)."},
                    },
                },
                "dialog": {
                    "type": "object",
                    "description": "Vários passos na mesma conexão TCP (máx. 20).",
                    "properties": {
                        "steps": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "send": {"type": "string", "description": "Texto a enviar (inclua \\r\\n)."},
                                    "send_base64": {"type": "string"},
                                    "until": {"type": "string", "description": "Lê até aparecer este texto."},
                                    "until_regex": {"type": "string", "description": "Lê até casar (multiline); ex. ^\\d{3} ."},
                                    "idle_ms": {"type": "integer", "description": "Sem until: encerra após esta ociosidade (padrão 300)."},
                                    "timeout_s": {"type": "number"},
                                    "starttls": {"type": "boolean", "description": "Passo que faz upgrade STARTTLS."},
                                },
                            },
                        },
                    },
                    "required": ["steps"],
                },
                "connect_only": {"type": "boolean", "description": "Só conecta (TCP) e mede o tempo."},
                "protocol": {"type": "string", "enum": ["tcp", "udp"], "default": "tcp"},
                "send": {"type": "string", "description": "Texto a enviar (opcional)."},
                "send_base64": {"type": "string", "description": "Bytes a enviar, em base64."},
                "until": {"type": "string", "description": "Para de ler ao ver este texto."},
                "read_bytes": {"type": "integer", "description": "Máximo a ler."},
                "timeout_s": {"type": "number"},
                "tls": {"type": "boolean", "description": "TLS direto (só tcp)."},
            },
            "required": [],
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


TERMINAL_JOB_DESCRIPTION = (
    "Roda um serviço de LONGA duração (dev server, watcher, build demorado) em segundo "
    "plano — no computador do usuário (satélite) quando conectado; senão no sandbox do "
    "servidor, se o plano permitir — e permite reanexar depois, mesmo em outro turno. "
    "action=start (command, cwd?) devolve um job_id e pede confirmação; "
    "action=list lista seus jobs; action=logs (job_id, since?) devolve a saída a partir do "
    "cursor `since` (use `next_since` da resposta anterior); action=stop (job_id) encerra. "
    "Para comandos curtos use `terminal`."
)


def register_terminal_job_tool(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    """Registra o stub ``terminal_job`` (execução SEMPRE no sandbox do gateway).

    Chamado só quando o spawn trouxe ``NEXUS_PLATFORM_TERMINAL_JOBS=1`` (grupo com
    ``terminal_max_jobs`` > 0). O ``start`` usa a mesma confirmação no chat do
    ``terminal``. Best-effort: falhar deixa a tool ausente, o que é seguro.
    """
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
    from platform_core.agent.llm import ToolSpec

    from .bridge import make_bridge_proxy

    if not gateway_url or registry.has("terminal_job"):
        return False
    spec = ToolSpec(
        name="terminal_job",
        description=TERMINAL_JOB_DESCRIPTION,
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "list", "logs", "stop"]},
                "command": {"type": "string", "description": "Comando do serviço (action=start)."},
                "cwd": {"type": "string", "description": "Diretório do job (start): pasta liberada no computador ou dentro de /workspace no sandbox."},
                "job_id": {"type": "string", "description": "Id devolvido por start (logs/stop)."},
                "since": {"type": "integer", "description": "Cursor de bytes da saída (logs)."},
                "max_bytes": {"type": "integer", "description": "Máximo a devolver (logs)."},
            },
            "required": ["action"],
        },
    )
    try:
        registry.register(
            _SimpleToolHandler(
                spec,
                make_bridge_proxy(
                    gateway_url, instance_token, "terminal_job", make_chat_approver(registry)
                ),
            )
        )
    except Exception:
        log.exception("bridge: falha ao registrar o stub de terminal_job")
        return False
    return True


FILESYSTEM_DESCRIPTION = (
    "Lê e escreve arquivos no COMPUTADOR do usuário (satélite), só dentro das pastas que ele "
    "liberou. action=read (path, offset?, max_bytes?), action=write (path, content, "
    "append?, create_dirs?), action=list (path) e action=stat (path). Sem satélite "
    "conectado a chamada fica na fila de pendências até o computador voltar. Para "
    "arquivos do servidor/cofre use vault_tool."
)


def register_filesystem_tool(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    """Registra o stub ``filesystem`` (execução SEMPRE no satélite, via gateway).

    O core não tem essa tool: o spec nasce aqui. Não há aprovação no worker — a
    confirmação de ``write`` é do satélite (política de pastas + `mutable`).
    Best-effort: falhar deixa a tool ausente, o que é seguro.
    """
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
    from platform_core.agent.llm import ToolSpec

    from .bridge import make_bridge_proxy

    if not gateway_url or registry.has("filesystem"):
        return False
    spec = ToolSpec(
        name="filesystem",
        description=FILESYSTEM_DESCRIPTION,
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "write", "list", "stat"]},
                "path": {"type": "string", "description": "Caminho absoluto ou com ~ no computador."},
                "content": {"type": "string", "description": "Texto a gravar (write)."},
                "append": {"type": "boolean", "description": "Acrescenta ao fim em vez de sobrescrever (write)."},
                "create_dirs": {"type": "boolean", "description": "Cria pastas ausentes (write)."},
                "offset": {"type": "integer", "description": "Byte inicial (read)."},
                "max_bytes": {"type": "integer", "description": "Máximo de bytes (read)."},
            },
            "required": ["action", "path"],
        },
    )
    try:
        registry.register(
            _SimpleToolHandler(spec, make_bridge_proxy(gateway_url, instance_token, "filesystem"))
        )
    except Exception:
        log.exception("bridge: falha ao registrar o stub de filesystem")
        return False
    return True
