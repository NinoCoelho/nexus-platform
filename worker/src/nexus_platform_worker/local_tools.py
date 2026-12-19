# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Tools whose resource lives on the user's machine — PHYSICAL ABSENCE from the
server worker (invariant no. 1 / docs/tools-classification.md).

The worker calls :func:`strip_machine_tools` on the built registry, BEFORE
any turn: each tool in this list is removed. Security by physical
absence — not by runtime permission. `ask_user` stays (server HITL via
gateway).

When the deployment turns on ``bridge_tools``, the removed tool comes back as a **proxy
stub**: the spec is the original (the LLM sees the normal tool), execution is dispatched
to the satellite by the gateway. Nothing in this process executes the tool.

Contract note: ``registry.specs()`` is **filtered** by progressive tool
discovery (only the core goes into the turn schema). Enumeration must
use the registered handlers — iterating ``specs()`` would leave ``browser``,
``page``, ``site_credentials`` e ``agent_delegate`` (todas escondidas)
**executable** on the server, which is exactly what the invariant forbids.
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


TARGET_DESCRIPTION = (
    "Which of the user's computers (satellites) runs this, by its alias from `list_devices` "
    "(e.g. 'laptop', 'srv-prod'). Optional when only one computer is connected or one is "
    "marked as default; REQUIRED otherwise. For terminal/terminal_job, 'server' = the "
    "platform's own sandbox."
)


def with_target(spec: Any) -> Any:
    """Copy of the spec with the optional ``target`` parameter (multi-satellite).

    Only the schema changes: the gateway strips ``target`` from the args before talking to the satellite."""
    import copy
    import dataclasses

    params = copy.deepcopy(spec.parameters)
    props = params.setdefault("properties", {})
    if "target" in props:
        return spec
    props["target"] = {"type": "string", "description": TARGET_DESCRIPTION}
    try:
        return dataclasses.replace(spec, parameters=params)
    except TypeError:
        return type(spec)(name=spec.name, description=spec.description, parameters=params)


def _registered_specs(registry: Any) -> dict[str, Any]:
    """Every registered handler, including those hidden by discovery."""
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
                f"invariant #1: could not remove the machine tool {name!r}"
            )
        removed.append(name)
        if name in bridge_tools and gateway_url:
            try:
                approve = make_chat_approver(registry) if name == "terminal" else None
                registry.register(
                    _SimpleToolHandler(
                        with_target(specs[name]) if name != "page" else specs[name],
                        make_bridge_proxy(gateway_url, instance_token, name, approve),
                    )
                )
                bridged.append(name)
            except Exception:  # bridge is best-effort — absent is safe
                log.exception("bridge: failed to register proxy stub of %s", name)
    return removed, bridged


# Labels of the destination card, in the user's language (``terminal.*`` catalog of the
# core). The constants below are the pt-BR text, kept for compatibility.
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
    """Destination choice in the chat for the terminal WITHOUT a connected satellite.

    Reuses ``ask_user`` (worker HITL: card in the chat, park, YOLO) in ``choice``
    mode. The prompt names the destination. Returns ``None`` = run on the
    server, ``APPROVE_WAIT`` = wait for the computer (pending queue),
    or the final text of the tool (cancelled/expired, or the "parked" sentinel,
    which the loop knows how to handle). "Do not ask again" only holds for the conversation
    (and for the lifetime of this worker) — it never becomes a user default.
    """
    import json as _json

    from platform_core.i18n import current_language, t

    from .bridge import APPROVE_WAIT, _session_id

    always_server: set[str] = set()

    def _final(code: str, message: str) -> str:
        return _json.dumps({"ok": False, "error": {"code": code, "message": message}})

    def _notice(info: dict[str, Any], lang: str) -> str:
        """Destination notice in the user's language; without a code (old gateway), the gateway text."""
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
    "Opens ONE TCP/UDP connection from the server, sends data and returns the response. "
    "DNS lookup (MX, A, TXT…): pass dns={name, type} and get the records already "
    "decoded — do not build packets. Port test (\"TCP ping\"): connect_only=true "
    "returns duration_ms. Real ICMP ping: ping={count, timeout_s} (IPv4 only, max 10) with host; returns loss and min/avg/max. "
    "Dialog over ONE connection (e.g. SMTP EHLO→MAIL FROM→RCPT TO): dialog={steps:[{send,until_regex|until,starttls}]}; "
    "the 1st step without send reads the banner; for multiline SMTP replies use until_regex '^\\d{3} '; "
    "DATA/BDAT is blocked on SMTP ports. Only destinations in your group's allowlist; "
    "the gateway enforces permissions and audits every call."
)


def register_socket_tool(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    """Registers the ``socket`` proxy stub (execution ALWAYS on the gateway).

    Called only when spawn brought ``NEXUS_PLATFORM_SOCKET=1`` (group enabled).
    Best-effort: failing leaves the tool absent, which is safe.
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
                "host": {"type": "string", "description": "Destination host or IP (with dns: resolver, default 8.8.8.8)."},
                "port": {"type": "integer", "description": "Port (with dns: default 53)."},
                "dns": {
                    "type": "object",
                    "description": "Consulta DNS pronta: o servidor monta e decodifica o pacote.",
                    "properties": {
                        "name": {"type": "string", "description": "Ex.: adimax.com.br"},
                        "type": {"type": "string", "description": "MX (default), A, AAAA, TXT, NS, CNAME, PTR, SOA, SRV."},
                    },
                    "required": ["name"],
                },
                "ping": {
                    "type": "object",
                    "description": "ICMP ping (IPv4): only needs host; port is ignored.",
                    "properties": {
                        "count": {"type": "integer", "description": "1-10 (default 4)."},
                        "timeout_s": {"type": "number", "description": "Wait for a reply (max 5)."},
                    },
                },
                "dialog": {
                    "type": "object",
                    "description": "Several steps on the same TCP connection (max 20).",
                    "properties": {
                        "steps": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "send": {"type": "string", "description": "Texto a enviar (inclua \\r\\n)."},
                                    "send_base64": {"type": "string"},
                                    "until": {"type": "string", "description": "Read until this text appears."},
                                    "until_regex": {"type": "string", "description": "Read until it matches (multiline); e.g. ^\\d{3} ."},
                                    "idle_ms": {"type": "integer", "description": "Without until: ends after this idle time (default 300)."},
                                    "timeout_s": {"type": "number"},
                                    "starttls": {"type": "boolean", "description": "Passo que faz upgrade STARTTLS."},
                                },
                            },
                        },
                    },
                    "required": ["steps"],
                },
                "connect_only": {"type": "boolean", "description": "Only connects (TCP) and measures the time."},
                "protocol": {"type": "string", "enum": ["tcp", "udp"], "default": "tcp"},
                "send": {"type": "string", "description": "Texto a enviar (opcional)."},
                "send_base64": {"type": "string", "description": "Bytes a enviar, em base64."},
                "until": {"type": "string", "description": "Para de ler ao ver este texto."},
                "read_bytes": {"type": "integer", "description": "Maximum to read."},
                "timeout_s": {"type": "number"},
                "tls": {"type": "boolean", "description": "Direct TLS (tcp only)."},
            },
            "required": [],
        },
    )
    try:
        registry.register(
            _SimpleToolHandler(spec, make_bridge_proxy(gateway_url, instance_token, "socket"))
        )
    except Exception:
        log.exception("bridge: failed to register the socket stub")
        return False
    return True


TERMINAL_JOB_DESCRIPTION = (
    "Runs a LONG-running service (dev server, watcher, slow build) in the background — "
    "on the user's computer (satellite) when connected; otherwise in the server "
    "sandbox, if the plan allows — and lets you reattach later, even in another turn. "
    "action=start (command, cwd?) returns a job_id and asks for confirmation; "
    "action=list lists your jobs; action=logs (job_id, since?) returns the output from "
    "the `since` cursor (use `next_since` from the previous response); action=stop (job_id) ends it. "
    "For short commands use `terminal`."
)


def register_terminal_job_tool(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    """Registers the ``terminal_job`` stub (execution ALWAYS in the gateway sandbox).

    Called only when spawn brought ``NEXUS_PLATFORM_TERMINAL_JOBS=1`` (group with
    ``terminal_max_jobs`` > 0). ``start`` uses the same chat confirmation as
    ``terminal``. Best-effort: failing leaves the tool absent, which is safe.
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
                "command": {"type": "string", "description": "Service command (action=start)."},
                "cwd": {"type": "string", "description": "Job directory (start): an allowed folder on the computer or inside /workspace in the sandbox."},
                "job_id": {"type": "string", "description": "Id devolvido por start (logs/stop)."},
                "since": {"type": "integer", "description": "Output byte cursor (logs)."},
                "max_bytes": {"type": "integer", "description": "Maximum to return (logs)."},
            },
            "required": ["action"],
        },
    )
    try:
        registry.register(
            _SimpleToolHandler(
                with_target(spec),
                make_bridge_proxy(
                    gateway_url, instance_token, "terminal_job", make_chat_approver(registry)
                ),
            )
        )
    except Exception:
        log.exception("bridge: failed to register the terminal_job stub")
        return False
    return True


FILESYSTEM_DESCRIPTION = (
    "Reads and writes files on the USER's COMPUTER (satellite), only inside the folders they "
    "allowed. action=read (path, offset?, max_bytes?), action=write (path, content, "
    "append?, create_dirs?), action=list (path) and action=stat (path). With no satellite "
    "connected the call waits in the pending queue until the computer is back. For "
    "server/vault files use vault_tool."
)


def register_filesystem_tool(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    """Registers the ``filesystem`` stub (execution ALWAYS on the satellite, via gateway).

    The core does not have this tool: the spec is born here. There is no approval in the worker — the
    ``write`` confirmation belongs to the satellite (folder policy + `mutable`).
    Best-effort: failing leaves the tool absent, which is safe.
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
                "max_bytes": {"type": "integer", "description": "Maximum bytes (read)."},
            },
            "required": ["action", "path"],
        },
    )
    try:
        registry.register(
            _SimpleToolHandler(
                with_target(spec), make_bridge_proxy(gateway_url, instance_token, "filesystem")
            )
        )
    except Exception:
        log.exception("bridge: failed to register the filesystem stub")
        return False
    return True


LIST_DEVICES_DESCRIPTION = (
    "Lists the user's computers (satellites) with alias, tags, OS, hostname, online status, "
    "which one is the default, the tools each exposes and the folders it may access. Call it "
    "before using terminal/filesystem/browser when more than one computer exists or when unsure "
    "where something should run; pass the chosen alias as `target`."
)


def register_list_devices_tool(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    """Registra ``list_devices`` (somente leitura; consulta o gateway)."""
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
    from platform_core.agent.llm import ToolSpec

    if not gateway_url or registry.has("list_devices"):
        return False

    async def _list(_args: dict[str, Any]) -> str:
        import json

        import httpx

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    f"{gateway_url}/internal/bridge/devices",
                    headers={"Authorization": f"Bearer {instance_token}"},
                )
            if resp.status_code == 200:
                return resp.text
            return json.dumps({"ok": False, "error": {"code": f"http_{resp.status_code}"}})
        except Exception as exc:  # gateway down — clear error for the loop
            return json.dumps({"ok": False, "error": {"code": "bridge_unreachable", "message": str(exc)}})

    spec = ToolSpec(
        name="list_devices",
        description=LIST_DEVICES_DESCRIPTION,
        parameters={"type": "object", "properties": {}},
    )
    try:
        registry.register(_SimpleToolHandler(spec, _list))
    except Exception:
        log.exception("bridge: failed to register list_devices")
        return False
    return True


NET_CHECK_DESCRIPTION = (
    "Read-only network diagnostics run FROM one of the user's computers (satellite), so they "
    "show what THAT machine can reach. action=ping (host, count?; min/avg/max/loss_percent), "
    "action=tcp (host, port: is the port open?; connect_ms), action=http (url: a single GET for "
    "health checks; returns status, ttfb_ms, total_ms, redirects, final_url, the first 2 KB of the "
    "body and, for https, tls_days_left/tls_not_after) and action=dns (host: addresses, resolve_ms). "
    "Pass `targets` (max 10: hosts, host:port or URLs, matching the action) to check several at "
    "once and get a results table. Unreachable is a normal result "
    "(`reachable:false` + error), not a tool failure. Works even on computers in read-only mode. "
    "Pass `target` to pick the machine."
)


def register_net_check_tool(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    """Registers the ``net_check`` stub (execution ALWAYS on a satellite, via gateway)."""
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
    from platform_core.agent.llm import ToolSpec

    from .bridge import make_bridge_proxy

    if not gateway_url or registry.has("net_check"):
        return False
    spec = ToolSpec(
        name="net_check",
        description=NET_CHECK_DESCRIPTION,
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["ping", "tcp", "http", "dns"]},
                "host": {"type": "string", "description": "Hostname or IP (ping, tcp)."},
                "port": {"type": "integer", "description": "TCP port 1-65535 (tcp)."},
                "url": {"type": "string", "description": "http(s) URL for one GET (http)."},
                "count": {"type": "integer", "description": "Ping packets, 1-10 (default 3)."},
                "targets": {
                    "type": "array",
                    "maxItems": 10,
                    "items": {"type": ["string", "object"]},
                    "description": "Run the same action on up to 10 targets: host (ping, dns), "
                    "host:port (tcp) or URL (http); an object overrides the other args per target.",
                },
                "timeout_ms": {"type": "integer", "description": "Per-check limit, 200-30000 (default 5000)."},
            },
            "required": ["action"],
        },
    )
    try:
        registry.register(
            _SimpleToolHandler(
                with_target(spec), make_bridge_proxy(gateway_url, instance_token, "net_check")
            )
        )
    except Exception:
        log.exception("bridge: failed to register the net_check stub")
        return False
    return True


SYS_CHECK_DESCRIPTION = (
    "Read-only health sensors of one of the user's computers (satellite), without running shell "
    "commands; same JSON on macOS and Linux. action=uptime (uptime, load average, hostname, os, "
    "kernel), cpu (usage total and per core, sampled ~1 s), memory (RAM/swap bytes and used_percent), "
    "disk (per mount: total/used/available/used_percent; optional `path` for the mount holding it), "
    "top (by=cpu|memory, limit<=20: name, pid, cpu_percent, memory_bytes; never command lines) and "
    "all (uptime+cpu+memory+disk). Prefer it over `terminal` (df, top, vm_stat) for resource "
    "checks. Works even on computers in read-only mode. Pass `target` to pick the machine."
)


def register_sys_check_tool(registry: Any, *, gateway_url: str, instance_token: str) -> bool:
    """Registers the ``sys_check`` stub (execution ALWAYS on a satellite, via gateway)."""
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
    from platform_core.agent.llm import ToolSpec

    from .bridge import make_bridge_proxy

    if not gateway_url or registry.has("sys_check"):
        return False
    spec = ToolSpec(
        name="sys_check",
        description=SYS_CHECK_DESCRIPTION,
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["uptime", "cpu", "memory", "disk", "top", "all"]},
                "path": {"type": "string", "description": "Only the disk holding this path (disk)."},
                "by": {"type": "string", "enum": ["cpu", "memory"], "description": "Sort key (top, default cpu)."},
                "limit": {"type": "integer", "description": "Processes to list, 1-20 (top, default 10)."},
            },
            "required": ["action"],
        },
    )
    try:
        registry.register(
            _SimpleToolHandler(
                with_target(spec), make_bridge_proxy(gateway_url, instance_token, "sys_check")
            )
        )
    except Exception:
        log.exception("bridge: failed to register the sys_check stub")
        return False
    return True


DESKTOP_OBSERVE_DESCRIPTION = (
    "Screenshot of one of the user's computers (satellite, macOS/Windows) plus the active window. "
    "Only for apps that have no API, CLI or browser route: prefer `terminal`, `filesystem` and "
    "`browser` first. The first call asks the person at the computer for approval (valid ~15 min) "
    "and a red bar shows while you control it. The image is saved in the vault (`image.vault_path`; "
    "`image.width`x`image.height` px) and is NOT inlined in this result. `scale` maps image px to "
    "screen px. `windows` lists visible windows (app, title, `display` index, bounds): use it to pick "
    "the right `display` instead of capturing every monitor. Call it again after every `desktop_act`, and stop and ask if the screen is not "
    "what you expect. Optional `display` (0-based). macOS only: pass `app` (e.g. \"TextEdit\") to capture ONE app's window "
    "without bringing it to the front (background mode, see `desktop_act`). Pass `target` to pick the machine."
)

DESKTOP_ACT_DESCRIPTION = (
    "Mouse/keyboard on one of the user's computers (satellite). Coordinates x,y are in the pixels "
    "of the last `desktop_observe` image. action=click|double_click|right_click|move (x,y), "
    "drag (x,y -> to_x,to_y), scroll (dy/dx lines, optional x,y), type (text, <=2000 chars), "
    "key (keys like `enter`, `cmd+c`, `ctrl+shift+t`), wait (ms<=10000). One action per call; "
    "observe again afterwards. Every click/double_click/right_click/drag REQUIRES `label`: say what "
    "you are clicking (e.g. \"button 7\", \"Send\"); risky ones (send, delete, pay...) ask the user again. "
    "The user can stop you at any time (Stop button or Ctrl+Alt+Shift+Esc): "
    "on `halted` stop and tell the user, do not retry; if a result has `user_moved` the user touched the mouse: observe again before the next action. Never type secrets "
    "you were not given for this task. macOS only, BACKGROUND MODE: add `app` (name from `windows`) to act on that app's "
    "window WITHOUT focusing it or touching the user's mouse/keyboard; coordinates are then pixels of "
    "`desktop_observe {app}`. Works: click/double_click/right_click, scroll, type, key (no cmd+ combos), wait, and "
    "`set_text` (replaces the focused field's whole text). No drag/move. Pass `target` to pick the machine."
)

_DESKTOP_KEEP = 5
_DESKTOP_MAX_AGE_S = 30 * 60


def _prune_desktop_images(folder: Any, *, now: float | None = None) -> None:
    """Keeps only the last `_DESKTOP_KEEP` screenshots and deletes those older than 30 min (they may contain secrets)."""
    import time

    cutoff = (now if now is not None else time.time()) - _DESKTOP_MAX_AGE_S
    files = sorted(folder.glob("*.jpg"))
    for old in files[:-_DESKTOP_KEEP]:
        old.unlink(missing_ok=True)
    for f in files[-_DESKTOP_KEEP:]:
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
        except OSError:
            pass


def _store_desktop_image(raw: str) -> str:
    """Swaps the result's base64 JPEG for a file in the vault (does not blow up the context)."""
    import base64
    import json
    import time

    try:
        payload = json.loads(raw)
    except Exception:
        return raw
    result = payload.get("result") if isinstance(payload, dict) else None
    image = result.get("image") if isinstance(result, dict) else None
    data = image.pop("data_b64", None) if isinstance(image, dict) else None
    if not data:
        return raw
    try:
        from platform_core.vault import resolve_path

        rel = f".desktop/{time.time_ns()}.jpg"
        full = resolve_path(rel)
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(base64.b64decode(data))
        _prune_desktop_images(full.parent)
        image["vault_path"] = rel
    except Exception:
        log.exception("bridge: failed to save the desktop screenshot to the vault")
        return json.dumps({"ok": False, "error": {"code": "screenshot_store_failed", "message": "could not save the screenshot"}})
    return json.dumps(payload)


def register_desktop_tools(registry: Any, *, gateway_url: str, instance_token: str) -> list[str]:
    """Registers ``desktop_observe`` and ``desktop_act`` (execution ALWAYS on a satellite, via gateway).

    Returns the registered names. The server only exposes these tools to groups with ``can_desktop``."""
    from platform_core.agent._loom_bridge.registry import _SimpleToolHandler
    from platform_core.agent.llm import ToolSpec

    from .bridge import make_bridge_proxy

    if not gateway_url:
        return []
    observe_proxy = make_bridge_proxy(gateway_url, instance_token, "desktop_observe")
    act_proxy = make_bridge_proxy(gateway_url, instance_token, "desktop_act")

    def _gate(tool: str) -> str | None:
        """Refuses (without touching the satellite) if the turn's model does not see images."""
        from platform_core import desktop_gate

        from .bridge import _session_id

        desktop_gate.mark_session(_session_id())  # the router keeps the next turns on vision
        return None if desktop_gate.turn_has_vision() else desktop_gate.refusal(tool)

    async def observe(args: dict[str, Any]) -> str:
        return _gate("desktop_observe") or _store_desktop_image(await observe_proxy(args))

    async def act(args: dict[str, Any]) -> str:
        return _gate("desktop_act") or await act_proxy(args)

    specs = [
        (
            ToolSpec(
                name="desktop_observe",
                description=DESKTOP_OBSERVE_DESCRIPTION,
                parameters={
                    "type": "object",
                    "properties": {
                        "display": {"type": "integer", "description": "Monitor index (default: primary)."},
                        "app": {"type": "string", "description": "macOS: capture this app's window in the background."},
                    },
                },
            ),
            observe,
        ),
        (
            ToolSpec(
                name="desktop_act",
                description=DESKTOP_ACT_DESCRIPTION,
                parameters={
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["click", "double_click", "right_click", "move", "drag", "scroll", "type", "key", "wait", "set_text"],
                        },
                        "x": {"type": "number"},
                        "y": {"type": "number"},
                        "to_x": {"type": "number"},
                        "to_y": {"type": "number"},
                        "dx": {"type": "number"},
                        "dy": {"type": "number"},
                        "text": {"type": "string"},
                        "keys": {"type": "string"},
                        "ms": {"type": "integer"},
                        "display": {"type": "integer"},
                        "app": {"type": "string", "description": "macOS background mode: act on this app's window without focusing it."},
                        "label": {
                            "type": "string",
                            "description": "Required for click/double_click/right_click/drag: what you are clicking.",
                        },
                    },
                    "required": ["action"],
                },
            ),
            act,
        ),
    ]
    done: list[str] = []
    for spec, handler in specs:
        if registry.has(spec.name):
            continue
        try:
            registry.register(_SimpleToolHandler(with_target(spec), handler))
            done.append(spec.name)
        except Exception:
            log.exception("bridge: failed to register the stub of %s", spec.name)
    return done
