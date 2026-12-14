"""Despacho do ``terminal`` para o sandbox do servidor (sem satélite).

Chamado por ``relay.bridge_dispatch`` quando NÃO há satélite do usuário
conectado e o plano libera ``can_server_terminal``. A confirmação do
usuário é obrigatória e acontece no CHAT (o worker pergunta; aqui só
verificamos o ``confirmed`` que o worker — código nosso — põe no corpo do
dispatch depois da aprovação real). O modelo nunca controla esse campo:
ele vem no nível do corpo, não em ``args``.

Segredos: ``env`` dos args é descartado — o sandbox não recebe credenciais.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi.responses import JSONResponse

from .terminal_sandbox import (
    WORKSPACE,
    SandboxBusy,
    SandboxUnavailable,
    TerminalPolicy,
    TerminalSandbox,
)

# Mensagem que o worker mostra no card de confirmação (destino explícito).
DESTINATION_NOTICE = (
    "Vai rodar no SERVIDOR, num sandbox isolado (sem acesso aos seus arquivos "
    "locais, programas ou rede da sua máquina)."
)


def _err(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "type": code, "message": message, **extra}},
        status_code=status,
    )


def _workspace_cwd(raw: Any) -> str | None | JSONResponse:
    """cwd pedido → caminho DENTRO do sandbox. Fora de /workspace: falha alto."""
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        return _err(400, "invalid_request", "`cwd` deve ser texto")
    text = raw.strip()
    if text in ("~", ".", "./"):
        return WORKSPACE
    if text.startswith("~/"):
        text = f"{WORKSPACE}/{text[2:]}"
    elif not text.startswith("/"):
        text = f"{WORKSPACE}/{text}"
    # normaliza sem tocar o disco do gateway (o caminho é do contêiner)
    parts: list[str] = []
    for seg in text.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    norm = "/" + "/".join(parts)
    if norm != WORKSPACE and not norm.startswith(WORKSPACE + "/"):
        return _err(
            400,
            "cwd_outside_sandbox",
            f"cwd {raw!r} não existe no sandbox do servidor — só {WORKSPACE} é gravável. "
            "Caminhos da sua máquina local só funcionam com o satélite conectado.",
        )
    return norm


async def server_terminal(
    *,
    sandbox: TerminalSandbox | None,
    store: Any,
    user: dict[str, Any],
    policy: TerminalPolicy,
    args: dict[str, Any],
    confirmed: bool,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> JSONResponse:
    if sandbox is None or not await sandbox.available():
        return _err(
            503,
            "server_terminal_unavailable",
            "o terminal no servidor não está disponível agora (sandbox desligado). "
            "Avise o administrador ou conecte o satélite.",
        )
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return _err(400, "invalid_request", "`command` é obrigatório")
    command = command.strip()
    cwd = _workspace_cwd(args.get("cwd"))
    if isinstance(cwd, JSONResponse):
        return cwd
    if not confirmed:
        # Destino é parte da operação: o worker mostra as opções ao usuário no
        # chat. "wait" só existe se o usuário TEM computador pareado (senão não
        # há o que esperar).
        devices = [
            d for d in store.list_devices(str(user["id"])) if not d.get("revoked_at")
        ]
        options = ["server", "wait", "cancel"] if devices else ["server", "cancel"]
        notice = DESTINATION_NOTICE
        if devices:
            name = devices[0].get("name") or "seu computador"
            notice = f"{name} está offline. " + DESTINATION_NOTICE
        return _err(
            409,
            "confirmation_required",
            notice,
            destination="server",
            command=command,
            cwd=cwd or WORKSPACE,
            options=options,
            device_name=(devices[0].get("name") if devices else None),
        )
    try:
        timeout_s = int(args.get("timeout_seconds") or policy.timeout_s)
    except (TypeError, ValueError):
        return _err(400, "invalid_request", "`timeout_seconds` deve ser número")

    user_id = str(user["id"])
    home = Path(str(user["home_path"]))
    op_id = uuid.uuid4().hex
    container = sandbox.container_name(user_id)
    started = time.monotonic()
    run = asyncio.ensure_future(
        sandbox.exec(
            user_id=user_id,
            op_id=op_id,
            command=command,
            cwd=cwd,
            timeout_s=timeout_s,
            workspace=home / "terminal-workspace",
            policy=policy,
            spill_dir=home / ".nexus-platform" / "vault" / ".tool-cache",
        )
    )
    try:
        # Stop na UI cancela o turno do worker, que fecha esta conexão: sem esse
        # watcher o comando seguiria rodando no sandbox até o timeout.
        while not run.done():
            await asyncio.wait({run}, timeout=0.5)
            if not run.done() and is_disconnected is not None and await is_disconnected():
                await sandbox.cancel(op_id)
                break
        result = await run
    except SandboxBusy as exc:
        return _err(429, "busy", str(exc))
    except SandboxUnavailable as exc:
        return _err(503, "server_terminal_unavailable", str(exc))
    except asyncio.CancelledError:
        await sandbox.cancel(op_id)
        run.cancel()
        with contextlib.suppress(BaseException):
            await run
        raise
    status = (
        "timeout" if result.timed_out else "cancelled" if result.cancelled
        else "ok" if result.ok else "failed"
    )
    store.insert_terminal_audit(
        user_id=user_id,
        op_id=op_id,
        command=command,
        cwd=cwd or WORKSPACE,
        exit_code=result.exit_code,
        status=status,
        duration_ms=result.duration_ms or int((time.monotonic() - started) * 1000),
        out_bytes=len(result.stdout) + len(result.stderr),
        container=container,
    )
    payload: dict[str, Any] = {
        "exit_code": result.exit_code,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "duration_ms": result.duration_ms,
        "timed_out": result.timed_out,
        "truncated": result.truncated,
        "executed_on": {
            "kind": "server",
            "sandbox": True,
            "os": "linux",
            "cwd": cwd or WORKSPACE,
            "network": policy.network,
        },
    }
    if result.stdout_ref:
        payload["stdout_ref"] = result.stdout_ref
    if result.stderr_ref:
        payload["stderr_ref"] = result.stderr_ref
    if result.error:
        payload["error"] = result.error
    return JSONResponse({"ok": result.ok, "call_id": op_id, "result": payload}, status_code=200)
