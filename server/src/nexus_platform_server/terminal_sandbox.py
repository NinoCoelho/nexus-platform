"""Terminal no servidor — sandbox por usuário gerido pelo gateway.

O ``terminal`` NUNCA roda no processo do worker (invariante nº 1, emendada):
workers compartilham o UID do gateway e leriam o banco/chaves do control
plane. Quando o usuário não tem satélite conectado e o plano libera
``can_server_terminal``, o gateway executa o comando num contêiner de longa
duração por usuário, com um único bind mount (``<home>/terminal-workspace``).

Contrato de segurança do contêiner (todos os flags abaixo são obrigatórios):

* usuário não root, ``--cap-drop ALL``, ``no-new-privileges``;
* rootfs somente leitura + ``tmpfs`` em ``/tmp``;
* limites de CPU, memória e processos vindos do plano;
* rede desligada por padrão (``--network none``);
* nenhum socket do Docker, nenhum segredo, nenhuma chave de provedor.

Toda a interação com o Docker passa por uma função injetável (``docker``),
então os testes cobrem o desenho sem daemon. O teste de isolamento com
Docker real fica em ``tests/test_terminal_sandbox_integration.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import platform
import re
import shlex
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .capabilities import plan_flags

log = logging.getLogger(__name__)

CONTAINER_PREFIX = "nexus-term-"
WORKSPACE = "/workspace"
DEFAULT_IMAGE = "nexus-terminal:latest"

# Saída inline por stream; acima disso o gateway grava o texto completo no
# tool-cache do vault do usuário e devolve só o ponteiro (bridge §6.4).
INLINE_LIMIT = 16_000
SPILL_LIMIT = 8_000_000  # corte duro do que cabe em memória/disco por stream

_USER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

DockerFn = Callable[..., Awaitable[tuple[int, bytes, bytes]]]


@dataclass(frozen=True)
class TerminalPolicy:
    """Limites efetivos de um usuário (vindos do plano, com defaults sãos)."""

    cpu: float = 1.0
    mem_mb: int = 512
    timeout_s: int = 120
    network: bool = False
    max_concurrent: int = 2
    pids: int = 256


def terminal_policy(plan: dict[str, Any] | None) -> TerminalPolicy | None:
    """``None`` quando o plano NÃO libera o terminal no servidor (default)."""
    flags = plan_flags(plan)
    if flags.get("can_server_terminal") is not True:
        return None

    def _num(key: str, default: float, lo: float, hi: float) -> float:
        try:
            value = float(flags.get(key, default))
        except (TypeError, ValueError):
            return default
        return min(max(value, lo), hi)

    return TerminalPolicy(
        cpu=_num("terminal_cpu", 1.0, 0.1, 8.0),
        mem_mb=int(_num("terminal_mem_mb", 512, 64, 16384)),
        timeout_s=int(_num("terminal_timeout_s", 120, 1, 3600)),
        network=flags.get("terminal_network") is True,
        max_concurrent=int(_num("terminal_max_concurrent", 2, 1, 8)),
    )


@dataclass
class ExecResult:
    ok: bool
    exit_code: int | None
    stdout: str = ""
    stderr: str = ""
    stdout_ref: str | None = None
    stderr_ref: str | None = None
    truncated: bool = False
    timed_out: bool = False
    cancelled: bool = False
    duration_ms: int = 0
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class SandboxUnavailable(RuntimeError):
    """Docker ausente/inoperante — o terminal no servidor não está disponível."""


class SandboxBusy(RuntimeError):
    """Limite de comandos concorrentes do usuário atingido."""


async def _real_docker(
    docker_bin: str, *args: str, timeout: float | None = None
) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        docker_bin,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()
        raise
    return proc.returncode if proc.returncode is not None else -1, out, err


class TerminalSandbox:
    """Ciclo de vida dos contêineres + execução de comandos."""

    def __init__(
        self,
        *,
        image: str = DEFAULT_IMAGE,
        docker_bin: str = "docker",
        idle_secs: int = 900,
        docker: DockerFn | None = None,
    ) -> None:
        self.image = image
        self.idle_secs = idle_secs
        self._docker: DockerFn = docker or (
            lambda *a, **k: _real_docker(docker_bin, *a, **k)  # type: ignore[misc]
        )
        self._locks: dict[str, asyncio.Lock] = {}
        self._sems: dict[str, asyncio.Semaphore] = {}
        self._last_used: dict[str, float] = {}
        self._ready: set[str] = set()
        self._inflight: dict[str, str] = {}  # op_id → user_id
        self._cancelled: set[str] = set()
        self._available: bool | None = None
        self._avail_at = 0.0

    # --- disponibilidade ------------------------------------------------
    async def available(self) -> bool:
        """Docker responde e a imagem existe (resultado em cache por 30 s)."""
        now = time.monotonic()
        if self._available is not None and now - self._avail_at < 30:
            return self._available
        ok = False
        try:
            rc, _, _ = await self._docker("image", "inspect", self.image, timeout=10)
            ok = rc == 0
        except Exception:
            ok = False
        self._available, self._avail_at = ok, now
        return ok

    # --- contêiner ------------------------------------------------------
    @staticmethod
    def container_name(user_id: str) -> str:
        if not _USER_ID_RE.match(user_id):
            raise ValueError("user_id inválido para nome de contêiner")
        return f"{CONTAINER_PREFIX}{user_id}"

    def run_args(
        self, user_id: str, workspace: Path, policy: TerminalPolicy
    ) -> list[str]:
        """Argumentos do ``docker run`` — a fonte única da postura de segurança."""
        # Linux: o dono do bind mount é o UID do gateway; Docker Desktop (macOS)
        # traduz ownership sozinho e rejeita uid arbitrário em alguns casos.
        uid_gid = (
            f"{os.getuid()}:{os.getgid()}" if platform.system() == "Linux" else "1000:1000"
        )
        args = [
            "run", "-d", "--init",
            "--name", self.container_name(user_id),
            "--user", uid_gid,
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--read-only",
            "--tmpfs", "/tmp:rw,size=256m",
            "--pids-limit", str(policy.pids),
            "--memory", f"{policy.mem_mb}m",
            "--memory-swap", f"{policy.mem_mb}m",
            "--cpus", str(policy.cpu),
            "--network", "bridge" if policy.network else "none",
            "-e", f"HOME={WORKSPACE}",
            "-e", "LANG=C.UTF-8",
            "-v", f"{workspace}:{WORKSPACE}:rw",
            "-w", WORKSPACE,
            "--label", "nexus.terminal=1",
            "--label", f"nexus.user={user_id}",
            self.image,
            "sleep", "infinity",
        ]
        return args

    async def _ensure_container(
        self, user_id: str, workspace: Path, policy: TerminalPolicy
    ) -> None:
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        async with lock:
            name = self.container_name(user_id)
            if user_id in self._ready:
                rc, out, _ = await self._docker(
                    "inspect", "-f", "{{.State.Running}}", name, timeout=10
                )
                if rc == 0 and out.strip() == b"true":
                    return
                self._ready.discard(user_id)
            # contêiner parado/antigo: recria com a política ATUAL do plano
            await self._docker("rm", "-f", name, timeout=30)
            workspace.mkdir(parents=True, exist_ok=True)
            rc, _, err = await self._docker(*self.run_args(user_id, workspace, policy), timeout=60)
            if rc != 0:
                raise SandboxUnavailable(
                    "não foi possível iniciar o sandbox: " + err.decode("utf-8", "replace")[:300]
                )
            self._ready.add(user_id)

    # --- execução -------------------------------------------------------
    async def exec(
        self,
        *,
        user_id: str,
        op_id: str,
        command: str,
        cwd: str | None,
        timeout_s: int,
        workspace: Path,
        policy: TerminalPolicy,
        spill_dir: Path | None = None,
    ) -> ExecResult:
        sem = self._sems.setdefault(user_id, asyncio.Semaphore(policy.max_concurrent))
        if sem.locked():
            raise SandboxBusy("muitos comandos em execução — aguarde um terminar")
        async with sem:
            await self._ensure_container(user_id, workspace, policy)
            self._last_used[user_id] = time.monotonic()
            self._inflight[op_id] = user_id
            name = self.container_name(user_id)
            timeout_s = max(1, min(int(timeout_s), policy.timeout_s))
            workdir = cwd or WORKSPACE
            # `timeout` do coreutils mata a árvore DENTRO do contêiner (matar o
            # cliente `docker exec` não mataria o processo). O op_id no env
            # permite o cancelamento por varredura de /proc.
            argv = [
                "exec", "-i", "-w", workdir,
                "-e", f"NEXUS_OP={op_id}",
                name, "timeout", "-k", "2", str(timeout_s), "sh", "-c", command,
            ]
            started = time.monotonic()
            try:
                rc, out, err = await self._docker(*argv, timeout=timeout_s + 15)
            except asyncio.CancelledError:
                await self.cancel(op_id)
                raise
            except asyncio.TimeoutError:
                await self.cancel(op_id)
                return ExecResult(
                    ok=False, exit_code=None, timed_out=True, error="timeout",
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
            finally:
                self._inflight.pop(op_id, None)
                self._last_used[user_id] = time.monotonic()
            duration = int((time.monotonic() - started) * 1000)
            if op_id in self._cancelled:
                self._cancelled.discard(op_id)
                return ExecResult(
                    ok=False, exit_code=None, cancelled=True, error="cancelado pelo usuário",
                    duration_ms=duration,
                )
            return self._finish(op_id, rc, out, err, duration, spill_dir, timeout_s)

    def _finish(
        self,
        op_id: str,
        rc: int,
        out: bytes,
        err: bytes,
        duration_ms: int,
        spill_dir: Path | None,
        timeout_s: int,
    ) -> ExecResult:
        timed_out = rc in (124, 137)  # `timeout` → 124; -k kill → 137
        # erro do próprio docker exec (cwd inexistente etc.) sai com 126/127/1 e
        # uma mensagem do daemon no stderr — repassada, sem ecoar nada interno.
        result = ExecResult(
            ok=(rc == 0 and not timed_out),
            exit_code=None if timed_out else rc,
            timed_out=timed_out,
            duration_ms=duration_ms,
        )
        for stream, data in (("stdout", out), ("stderr", err)):
            text = data[:SPILL_LIMIT].decode("utf-8", "replace")
            if len(text) > INLINE_LIMIT:
                result.truncated = True
                ref = self._spill(spill_dir, f"{op_id}-{stream}", text)
                setattr(result, f"{stream}_ref", ref)
                text = text[:INLINE_LIMIT]
            setattr(result, stream, text)
        if timed_out:
            result.error = f"timeout após {timeout_s}s"
        return result

    @staticmethod
    def _spill(spill_dir: Path | None, name: str, text: str) -> str | None:
        if spill_dir is None:
            return None
        try:
            spill_dir.mkdir(parents=True, exist_ok=True)
            (spill_dir / f"terminal-{name}.txt").write_text(text, encoding="utf-8")
            return f"vault://.tool-cache/terminal-{name}.txt"
        except OSError:
            log.exception("terminal: falha ao gravar o spill de %s", name)
            return None

    async def cancel(self, op_id: str) -> None:
        """Mata o processo do comando por varredura de /proc (env NEXUS_OP)."""
        user_id = self._inflight.get(op_id)
        if user_id is None:
            return
        self._cancelled.add(op_id)
        script = (
            f"for p in /proc/[0-9]*; do tr '\\0' '\\n' < $p/environ 2>/dev/null "
            f"| grep -qx {shlex.quote('NEXUS_OP=' + op_id)} && kill -9 ${{p#/proc/}}; done"
        )
        with contextlib.suppress(Exception):
            await self._docker(
                "exec", self.container_name(user_id), "sh", "-c", script, timeout=10
            )

    # --- manutenção -----------------------------------------------------
    async def sweep(self) -> list[str]:
        """Remove contêineres ociosos (o workspace persiste no disco)."""
        now = time.monotonic()
        gone: list[str] = []
        for user_id, last in list(self._last_used.items()):
            busy = any(u == user_id for u in self._inflight.values())
            if busy or now - last < self.idle_secs:
                continue
            await self.remove(user_id)
            gone.append(user_id)
        return gone

    async def remove(self, user_id: str) -> None:
        with contextlib.suppress(Exception):
            await self._docker("rm", "-f", self.container_name(user_id), timeout=30)
        self._ready.discard(user_id)
        self._last_used.pop(user_id, None)

    async def reap_orphans(self) -> int:
        """No boot do gateway: remove contêineres de uma execução anterior."""
        try:
            rc, out, _ = await self._docker(
                "ps", "-aq", "--filter", "label=nexus.terminal=1", timeout=15
            )
        except Exception:
            return 0
        ids = out.decode().split()
        if rc == 0 and ids:
            with contextlib.suppress(Exception):
                await self._docker("rm", "-f", *ids, timeout=60)
        return len(ids)

    async def shutdown(self) -> None:
        for user_id in list(self._ready):
            await self.remove(user_id)
