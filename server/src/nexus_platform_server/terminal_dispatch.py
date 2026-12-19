# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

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
import base64
import contextlib
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi.responses import JSONResponse, StreamingResponse

from .terminal_sandbox import (
    WORKSPACE,
    dir_size_bytes,
    SandboxBusy,
    SandboxUnavailable,
    TerminalPolicy,
    TerminalSandbox,
)

# Mensagem que o worker mostra no card de confirmação (destino explícito).
DESTINATION_NOTICE = (
    "It will run on the SERVER, in an isolated sandbox (no access to your local "
    "files, programs or network)."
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
            f"cwd {raw!r} does not exist in the server sandbox — only {WORKSPACE} is writable. "
            "Paths on your local machine only work with the satellite connected.",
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
    auto_confirm: bool = False,
    stream: bool = False,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> JSONResponse:
    if sandbox is None or not await sandbox.available():
        return _err(
            503,
            "server_terminal_unavailable",
            "the server terminal is unavailable right now (sandbox disabled). "
            "Tell the administrator or connect the satellite.",
        )
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return _err(400, "invalid_request", "`command` is required")
    command = command.strip()
    cwd = _workspace_cwd(args.get("cwd"))
    if isinstance(cwd, JSONResponse):
        return cwd
    auto_confirmed = auto_confirm and not confirmed
    confirmed = confirmed or auto_confirm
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
            name = devices[0].get("name") or "your computer"
            notice = f"{name} is offline. " + DESTINATION_NOTICE
        return _err(
            409,
            "confirmation_required",
            notice,
            destination="server",
            command=command,
            cwd=cwd or WORKSPACE,
            options=options,
            device_name=(devices[0].get("name") if devices else None),
            notice_code="server_offline" if devices else "server_sandbox",
        )
    try:
        timeout_s = int(args.get("timeout_seconds") or policy.timeout_s)
    except (TypeError, ValueError):
        return _err(400, "invalid_request", "`timeout_seconds` must be a number")

    # Cota de disco do /workspace: verificada ANTES de cada comando.
    workspace = Path(str(user["home_path"])) / "terminal-workspace"
    quota = await _check_quota(workspace, policy)
    if isinstance(quota, JSONResponse):
        return quota

    run_args = dict(
        sandbox=sandbox, store=store, user=user, policy=policy, command=command, cwd=cwd,
        timeout_s=timeout_s, is_disconnected=is_disconnected, auto_confirmed=auto_confirmed,
        workspace=workspace,
    )
    if not stream:
        return await _execute(**run_args)
    return StreamingResponse(_ndjson(run_args), media_type="application/x-ndjson")


async def _workspace_report(workspace: Path, policy: TerminalPolicy) -> dict[str, Any]:
    """Uso do /workspace DEPOIS do comando (vai no resultado, o modelo vê)."""
    if not workspace.exists():
        return {"used_mb": 0.0, "quota_mb": policy.disk_mb, "over_quota": False}
    limit = policy.disk_mb * 1024 * 1024 if policy.disk_mb > 0 else None
    used = await asyncio.to_thread(dir_size_bytes, workspace, stop_after=limit)
    over = limit is not None and used >= limit
    report: dict[str, Any] = {"used_mb": _mb(used), "quota_mb": policy.disk_mb, "over_quota": over}
    if over:
        report["note"] = "/workspace quota reached: further commands will be refused until space is freed"
    return report


def _mb(n: int) -> float:
    return round(n / (1024 * 1024), 2)


async def _check_quota(workspace: Path, policy: TerminalPolicy) -> dict[str, Any] | JSONResponse:
    """Uso do /workspace antes do comando. Acima da cota: recusa com instrução."""
    if policy.disk_mb <= 0 or not workspace.exists():
        return {"quota_mb": policy.disk_mb, "used_mb": 0.0}
    limit = policy.disk_mb * 1024 * 1024
    used = await asyncio.to_thread(dir_size_bytes, workspace, stop_after=limit)
    if used >= limit:
        return _err(
            413,
            "workspace_quota_exceeded",
            f"the server terminal /workspace is full ({_mb(used)} MB of "
            f"{policy.disk_mb} MB). Delete files (rm) or ask the user to use "
            "'Clear workspace' in settings.",
            used_mb=_mb(used),
            quota_mb=policy.disk_mb,
        )
    return {"quota_mb": policy.disk_mb, "used_mb": _mb(used)}


async def _ndjson(run_args: dict[str, Any]):
    """Streaming parcial (bridge §6.4): ``tool_progress`` em chunks + resultado final.

    Linhas NDJSON: ``{"type":"tool_progress","seq","stream","chunk_b64"}`` e, por
    último, ``{"type":"tool_result","status":<http>,"body":{...}}``.
    """
    q: asyncio.Queue[tuple[str, bytes]] = asyncio.Queue()
    task = asyncio.ensure_future(
        _execute(**run_args, on_chunk=lambda name, data: q.put_nowait((name, data)))
    )
    seq = 0
    try:
        while not task.done() or not q.empty():
            try:
                name, data = await asyncio.wait_for(q.get(), timeout=0.25)
            except asyncio.TimeoutError:
                continue
            seq += 1
            yield json.dumps(
                {"type": "tool_progress", "seq": seq, "stream": name,
                 "chunk_b64": base64.b64encode(data).decode()}
            ) + "\n"
        resp = await task
        yield json.dumps(
            {"type": "tool_result", "status": resp.status_code, "body": json.loads(resp.body)}
        ) + "\n"
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(BaseException):
                await task


async def _execute(
    *,
    sandbox: TerminalSandbox,
    store: Any,
    user: dict[str, Any],
    policy: TerminalPolicy,
    command: str,
    cwd: str | None,
    timeout_s: int,
    workspace: Path,
    is_disconnected: Callable[[], Awaitable[bool]] | None,
    auto_confirmed: bool,
    on_chunk: Callable[[str, bytes], None] | None = None,
) -> JSONResponse:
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
            workspace=workspace,
            policy=policy,
            spill_dir=home / ".nexus-platform" / "vault" / ".tool-cache",
            **({"on_chunk": on_chunk} if on_chunk is not None else {}),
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
            "network": _network_mode(policy),
        },
    }
    payload["workspace"] = await _workspace_report(workspace, policy)
    if auto_confirmed:
        payload["executed_on"]["auto_confirmed"] = "skill_runs_on"
    if result.stdout_ref:
        payload["stdout_ref"] = result.stdout_ref
    if result.stderr_ref:
        payload["stderr_ref"] = result.stderr_ref
    if result.error:
        payload["error"] = result.error
    return JSONResponse({"ok": result.ok, "call_id": op_id, "result": payload}, status_code=200)


# --- terminal_job: serviços de longa duração no sandbox ---------------------------
_JOB_ACTIONS = ("start", "list", "logs", "stop")


async def server_terminal_job(
    *,
    sandbox: TerminalSandbox | None,
    store: Any,
    user: dict[str, Any],
    policy: TerminalPolicy,
    args: dict[str, Any],
    confirmed: bool,
) -> JSONResponse:
    """start (pede confirmação) / list / logs (cursor `since`) / stop.

    O job é destacado do turno: sobrevive a Stop, recarga da página e novos
    turnos; o agente (ou o usuário, em outra conversa) o reanexa pelo `job_id`.
    """
    if policy.max_jobs <= 0:
        return _err(
            403,
            "terminal_jobs_not_enabled",
            "long-running jobs are not enabled for your group — ask the administrator",
        )
    action = args.get("action")
    if action not in _JOB_ACTIONS:
        return _err(400, "invalid_request", f"`action` must be one of {', '.join(_JOB_ACTIONS)}")
    if sandbox is None or not await sandbox.available():
        return _err(
            503,
            "server_terminal_unavailable",
            "the server terminal is unavailable right now (sandbox disabled).",
        )
    user_id = str(user["id"])
    home = Path(str(user["home_path"]))
    container = sandbox.container_name(user_id)
    executed_on = {"kind": "server", "sandbox": True, "os": "linux", "network": _network_mode(policy)}

    def _audit(command: str, status: str, job_id: str) -> None:
        store.insert_terminal_audit(
            user_id=user_id, op_id=job_id, command=command, cwd="", exit_code=None,
            status=status, duration_ms=0, out_bytes=0, container=container,
        )

    if action == "start":
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            return _err(400, "invalid_request", "`command` is required")
        command = command.strip()
        cwd = _workspace_cwd(args.get("cwd"))
        if isinstance(cwd, JSONResponse):
            return cwd
        if not confirmed:
            return _err(
                409,
                "confirmation_required",
                DESTINATION_NOTICE
                + f" The service keeps running in the BACKGROUND until it finishes, is stopped or "
                f"reaches {policy.job_timeout_s // 60} min.",
                destination="server",
                command=command,
                cwd=cwd or WORKSPACE,
                options=["server", "cancel"],
                device_name=None,
                notice_code="server_job",
                job_minutes=policy.job_timeout_s // 60,
            )
        try:
            job = await sandbox.start_job(
                user_id=user_id, command=command, cwd=cwd,
                workspace=home / "terminal-workspace", policy=policy,
            )
        except SandboxBusy as exc:
            return _err(429, "busy", str(exc))
        except SandboxUnavailable as exc:
            return _err(503, "server_terminal_unavailable", str(exc))
        _audit(command, "job_started", job["job_id"])
        return JSONResponse(
            {"ok": True, "call_id": job["job_id"], "result": {**job, "executed_on": executed_on}}
        )

    if action == "list":
        return JSONResponse(
            {"ok": True, "call_id": "", "result": {"jobs": await sandbox.list_jobs(user_id),
                                                  "executed_on": executed_on}}
        )

    job_id = str(args.get("job_id") or "")
    try:
        if action == "logs":
            view = await sandbox.job_logs(
                user_id, job_id, since=int(args.get("since") or 0),
                max_bytes=int(args.get("max_bytes") or 64_000),
            )
        else:
            view = await sandbox.stop_job(user_id, job_id)
            _audit(str(view.get("command") or ""), "job_stopped", job_id)
    except KeyError:
        return _err(404, "job_not_found", f"job {job_id!r} does not exist (or was already discarded)")
    except (TypeError, ValueError):
        return _err(400, "invalid_request", "`since`/`max_bytes` must be numbers")
    return JSONResponse({"ok": True, "call_id": job_id, "result": {**view, "executed_on": executed_on}})


def _network_mode(policy) -> str:
    """Rede do sandbox para o modelo e a UI: "none" | "filtered" | "open"."""
    if policy.egress_allow:
        return "filtered"
    return "open" if policy.network else "none"
