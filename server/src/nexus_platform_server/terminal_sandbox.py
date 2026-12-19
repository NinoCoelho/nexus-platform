# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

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
import json
import re
import secrets
import shlex
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .capabilities import plan_flags
from .egress_proxy import parse_pattern

log = logging.getLogger(__name__)

CONTAINER_PREFIX = "nexus-term-"
WORKSPACE = "/workspace"
DEFAULT_IMAGE = "nexus-terminal:latest"
EGRESS_NET = "nexus-term-internal"  # rede --internal: sem rota para fora
EGRESS_NAME = "nexus-term-egress"  # sidecar do proxy (Docker DNS na rede interna)
EGRESS_PORT = 3128

# Saída inline por stream; acima disso o gateway grava o texto completo no
# tool-cache do vault do usuário e devolve só o ponteiro (bridge §6.4).
INLINE_LIMIT = 16_000
SPILL_LIMIT = 8_000_000  # corte duro do que cabe em memória/disco por stream

_USER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")
JOBS_DIR = f"{WORKSPACE}/.nexus-jobs"
JOB_LOG_MAX = 64_000  # bytes devolvidos por chamada de logs

DockerFn = Callable[..., Awaitable[tuple[int, bytes, bytes]]]
# on_chunk("stdout"|"stderr", bytes) — chamado a cada pedaço lido (<= CHUNK_MAX)
ChunkFn = Callable[[str, bytes], None]
CHUNK_MAX = 256 * 1024  # bridge-protocol §6.4: tool_progress <= 256 KiB por chunk


@dataclass(frozen=True)
class TerminalPolicy:
    """Limites efetivos de um usuário (vindos do plano, com defaults sãos)."""

    cpu: float = 1.0
    mem_mb: int = 512
    timeout_s: int = 120
    network: bool = False
    max_concurrent: int = 2
    pids: int = 256
    max_jobs: int = 0  # 0 = jobs de longa duração desligados (opt-in por plano)
    egress_allow: tuple[str, ...] = ()  # não vazio ⇒ rede FILTRADA por este proxy
    job_timeout_s: int = 3600
    disk_mb: int = 1024  # cota do /workspace; 0 = sem cota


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

    raw_allow = flags.get("terminal_egress_allow")
    allow: tuple[str, ...] = ()
    if isinstance(raw_allow, list):
        allow = tuple(
            str(x).strip().lower()
            for x in raw_allow[:50]
            if isinstance(x, str) and len(x) <= 253 and parse_pattern(x) is not None
        )
    return TerminalPolicy(
        egress_allow=allow,
        cpu=_num("terminal_cpu", 1.0, 0.1, 8.0),
        mem_mb=int(_num("terminal_mem_mb", 512, 64, 16384)),
        timeout_s=int(_num("terminal_timeout_s", 120, 1, 3600)),
        network=flags.get("terminal_network") is True,
        max_concurrent=int(_num("terminal_max_concurrent", 2, 1, 8)),
        max_jobs=int(_num("terminal_max_jobs", 0, 0, 4)),
        job_timeout_s=int(_num("terminal_job_timeout_s", 3600, 60, 86400)),
        disk_mb=int(_num("terminal_disk_mb", 1024, 0, 1_048_576)),
    )


def dir_size_bytes(root: Path, *, stop_after: int | None = None) -> int:
    """Bytes ocupados sob ``root`` (symlinks não seguidos; hardlinks contados 1x).

    ``stop_after`` interrompe a varredura quando o total passa do limite — para
    verificar cota não precisamos do tamanho exato de um workspace gigante.
    """
    total = 0
    seen: set[tuple[int, int]] = set()
    stack = [str(root)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            if st.st_nlink > 1:
                                key = (st.st_dev, st.st_ino)
                                if key in seen:
                                    continue
                                seen.add(key)
                            total += getattr(st, "st_blocks", 0) * 512 or st.st_size
                    except OSError:
                        continue
        except OSError:
            continue
        if stop_after is not None and total > stop_after:
            return total
    return total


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


async def _real_docker_stream(
    docker_bin: str, *args: str, timeout: float | None = None, on_chunk: ChunkFn | None = None
) -> tuple[int, bytes, bytes]:
    """Como ``_real_docker``, mas entrega a saída em pedaços à medida que chega.

    Acumula (até SPILL_LIMIT por stream, o resto é descartado mas drenado) para
    o resultado final continuar idêntico ao do caminho sem streaming.
    """
    proc = await asyncio.create_subprocess_exec(
        docker_bin,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,
    )
    bufs = {"stdout": bytearray(), "stderr": bytearray()}

    async def _pump(name: str, reader: asyncio.StreamReader) -> None:
        while True:
            data = await reader.read(CHUNK_MAX)
            if not data:
                return
            room = SPILL_LIMIT - len(bufs[name])
            if room > 0:
                bufs[name] += data[:room]
            if on_chunk is not None:
                with contextlib.suppress(Exception):  # sink ruim nunca derruba o comando
                    on_chunk(name, data)

    assert proc.stdout is not None and proc.stderr is not None
    try:
        await asyncio.wait_for(
            asyncio.gather(_pump("stdout", proc.stdout), _pump("stderr", proc.stderr), proc.wait()),
            timeout=timeout,
        )
    except (asyncio.TimeoutError, asyncio.CancelledError):
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()
        raise
    rc = proc.returncode if proc.returncode is not None else -1
    return rc, bytes(bufs["stdout"]), bytes(bufs["stderr"])


def _container_uid_gid() -> str:
    return f"{os.getuid()}:{os.getgid()}" if platform.system() == "Linux" else "1000:1000"


@dataclass
class _Job:
    id: str
    user_id: str
    command: str
    cwd: str
    started: float
    deadline: float  # o `timeout` do wrapper garante que acabou depois disto
    finished: bool = False
    stopped: bool = False
    exit_code: int | None = None

    def live(self) -> bool:
        return not (self.finished or self.stopped) and time.monotonic() < self.deadline + 5


class TerminalSandbox:
    """Ciclo de vida dos contêineres + execução de comandos."""

    def __init__(
        self,
        *,
        image: str = DEFAULT_IMAGE,
        docker_bin: str = "docker",
        idle_secs: int = 900,
        docker: DockerFn | None = None,
        docker_stream: DockerFn | None = None,
        egress_dir: Path | None = None,
    ) -> None:
        self.image = image
        self.egress_dir = egress_dir
        self._egress_tokens: dict[str, str] = {}
        self._egress_rules_text = ""
        self._egress_up = False
        self._allow_of: dict[str, tuple[str, ...]] = {}
        self.idle_secs = idle_secs
        self._docker: DockerFn = docker or (
            lambda *a, **k: _real_docker(docker_bin, *a, **k)  # type: ignore[misc]
        )
        # Streaming: com `docker` injetado (testes) e sem `docker_stream`, a saída
        # é entregue em chunks ao fim do comando (mesma interface, não incremental).
        if docker_stream is not None:
            self._docker_stream: DockerFn = docker_stream
        elif docker is None:
            self._docker_stream = (
                lambda *a, **k: _real_docker_stream(docker_bin, *a, **k)  # type: ignore[misc]
            )
        else:
            self._docker_stream = self._replay_stream
        self._locks: dict[str, asyncio.Lock] = {}
        self._sems: dict[str, asyncio.Semaphore] = {}
        self._last_used: dict[str, float] = {}
        self._ready: set[str] = set()
        self._inflight: dict[str, str] = {}  # op_id → user_id
        self._cancelled: set[str] = set()
        self._jobs: dict[str, _Job] = {}
        self._available: bool | None = None
        self._avail_at = 0.0

    async def _replay_stream(
        self, *args: str, timeout: float | None = None, on_chunk: ChunkFn | None = None
    ) -> tuple[int, bytes, bytes]:
        rc, out, err = await self._docker(*args, timeout=timeout)
        if on_chunk is not None:
            for name, data in (("stdout", out), ("stderr", err)):
                for i in range(0, len(data), CHUNK_MAX):
                    on_chunk(name, data[i : i + CHUNK_MAX])
        return rc, out, err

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
            raise ValueError("invalid user_id for container name")
        return f"{CONTAINER_PREFIX}{user_id}"

    def run_args(
        self,
        user_id: str,
        workspace: Path,
        policy: TerminalPolicy,
        egress_token: str | None = None,
    ) -> list[str]:
        """Argumentos do ``docker run`` — a fonte única da postura de segurança."""
        # Linux: o dono do bind mount é o UID do gateway; Docker Desktop (macOS)
        # traduz ownership sozinho e rejeita uid arbitrário em alguns casos.
        uid_gid = _container_uid_gid()
        filtered = bool(policy.egress_allow)
        if filtered and not egress_token:
            raise ValueError("filtered network requires the egress proxy token")
        network = EGRESS_NET if filtered else ("bridge" if policy.network else "none")
        proxy_env: list[str] = []
        if filtered:
            url = f"http://{user_id}:{egress_token}@{EGRESS_NAME}:{EGRESS_PORT}"
            for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                proxy_env += ["-e", f"{key}={url}"]
            proxy_env += ["-e", "NO_PROXY=", "-e", "no_proxy="]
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
            "--network", network,
            "-e", f"HOME={WORKSPACE}",
            "-e", "LANG=C.UTF-8",
            *proxy_env,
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
            token = None
            if policy.egress_allow:
                token = await self._provision_egress(user_id, policy)
            rc, _, err = await self._docker(
                *self.run_args(user_id, workspace, policy, token), timeout=60
            )
            if rc != 0:
                raise SandboxUnavailable(
                    "could not start the sandbox: " + err.decode("utf-8", "replace")[:300]
                )
            self._ready.add(user_id)

    # --- rede filtrada (proxy de saída com lista de domínios) ------------------
    # Rede `--internal` (sem rota para fora) + sidecar do proxy ligado a ela e à
    # bridge. O sandbox só alcança o proxy (`HTTP(S)_PROXY`, token por contêiner);
    # a lista de domínios do grupo vive em `rules.json` (recarregado pelo proxy).
    def _sync_rules(self, user_id: str, policy: TerminalPolicy) -> None:
        if user_id in self._egress_tokens:
            self._allow_of[user_id] = policy.egress_allow
            self._rewrite_rules()

    def _rewrite_rules(self) -> None:
        if self.egress_dir is None:
            return
        tokens = {t: {"user": u, "allow": list(self._allow_of.get(u, ()))} for u, t in self._egress_tokens.items()}
        text = json.dumps({"tokens": tokens}, sort_keys=True)
        if text != self._egress_rules_text:
            self.egress_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self.egress_dir / "rules.json.tmp"
            tmp.write_text(text, encoding="utf-8")
            tmp.chmod(0o600)
            tmp.replace(self.egress_dir / "rules.json")
            self._egress_rules_text = text

    async def _provision_egress(self, user_id: str, policy: TerminalPolicy) -> str:
        if self.egress_dir is None:
            raise SandboxUnavailable("filtered network not configured on this gateway (egress_dir)")
        await self._ensure_egress_infra()
        self._egress_tokens[user_id] = secrets.token_hex(16)
        self._sync_rules(user_id, policy)
        return self._egress_tokens[user_id]

    async def _ensure_egress_infra(self) -> None:
        if self._egress_up:
            rc, out, _ = await self._docker("inspect", "-f", "{{.State.Running}}", EGRESS_NAME, timeout=10)
            if rc == 0 and out.strip() == b"true":
                return
            self._egress_up = False
        assert self.egress_dir is not None
        self.egress_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        script = Path(__file__).with_name("egress_proxy.py")
        rc, _, _ = await self._docker("network", "inspect", EGRESS_NET, timeout=10)
        if rc != 0:
            rc, _, err = await self._docker("network", "create", "--internal", EGRESS_NET, timeout=20)
            if rc != 0:
                raise SandboxUnavailable("falha ao criar a rede interna: " + err.decode()[:200])
        await self._docker("rm", "-f", EGRESS_NAME, timeout=30)
        rc, _, err = await self._docker(
            "run", "-d", "--init", "--name", EGRESS_NAME, "--network", EGRESS_NET,
            "--user", _container_uid_gid(),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "--tmpfs", "/tmp:rw,size=16m", "--pids-limit", "256", "--memory", "256m",
            "--log-opt", "max-size=10m", "--log-opt", "max-file=3",
            "--label", "nexus.terminal=1", "--label", "nexus.role=egress",
            "-e", "EGRESS_RULES=/egress/rules.json", "-e", f"EGRESS_PORT={EGRESS_PORT}",
            "-v", f"{script}:/egress_proxy.py:ro", "-v", f"{self.egress_dir}:/egress:ro",
            self.image, "python", "/egress_proxy.py", timeout=60,
        )
        if rc != 0:
            raise SandboxUnavailable("failed to start the egress proxy: " + err.decode()[:200])
        rc, _, err = await self._docker("network", "connect", "bridge", EGRESS_NAME, timeout=20)
        if rc != 0:
            raise SandboxUnavailable("falha ao ligar o proxy à rede externa: " + err.decode()[:200])
        for _ in range(40):  # espera o proxy escutar
            rc, _, _ = await self._docker(
                "exec", EGRESS_NAME, "python", "-c",
                f"import socket;socket.create_connection(('127.0.0.1',{EGRESS_PORT}),1)", timeout=5,
            )
            if rc == 0:
                self._egress_up = True
                return
            await asyncio.sleep(0.25)
        raise SandboxUnavailable("the egress proxy did not become ready")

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
        on_chunk: ChunkFn | None = None,
    ) -> ExecResult:
        sem = self._sems.setdefault(user_id, asyncio.Semaphore(policy.max_concurrent))
        if sem.locked():
            raise SandboxBusy("too many commands running — wait for one to finish")
        async with sem:
            await self._ensure_container(user_id, workspace, policy)
            self._sync_rules(user_id, policy)  # mudança na lista vale já no próximo comando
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
                if on_chunk is not None:
                    rc, out, err = await self._docker_stream(
                        *argv, timeout=timeout_s + 15, on_chunk=on_chunk
                    )
                else:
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
                    ok=False, exit_code=None, cancelled=True, error="cancelled by the user",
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
            result.error = f"timeout after {timeout_s}s"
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
        await self._kill(user_id, op_id)

    async def _kill(self, user_id: str, op_id: str) -> None:
        script = (
            f"for p in /proc/[0-9]*; do tr '\\0' '\\n' < $p/environ 2>/dev/null "
            f"| grep -qx {shlex.quote('NEXUS_OP=' + op_id)} && kill -9 ${{p#/proc/}}; done"
        )
        with contextlib.suppress(Exception):
            await self._docker(
                "exec", self.container_name(user_id), "sh", "-c", script, timeout=10
            )

    # --- jobs de longa duração (dev server, watcher) -------------------------
    # Destacados do cliente `docker exec` (`exec -d`): continuam rodando enquanto
    # o gateway/worker/turno vão e vêm, e podem ser reanexados por `job_id`.
    # Estado em memória do gateway: jobs morrem com o contêiner (evicção por
    # inatividade é adiada enquanto há job vivo; reiniciar o gateway os encerra).
    # O log é lido DENTRO do contêiner (`docker exec tail`), nunca pelo host:
    # o sandbox poderia trocar o arquivo por um symlink para um arquivo do host.
    def _own_job(self, user_id: str, job_id: str) -> _Job:
        job = self._jobs.get(job_id) if _JOB_ID_RE.match(job_id or "") else None
        if job is None or job.user_id != user_id:
            raise KeyError(job_id)
        return job

    async def _refresh(self, job: _Job) -> None:
        if job.finished or job.stopped:
            return
        rc, out, _ = await self._docker(
            "exec", self.container_name(job.user_id), "sh", "-c",
            f"cat {JOBS_DIR}/{job.id}.exit 2>/dev/null", timeout=10,
        )
        text = out.decode().strip()
        if rc == 0 and text.lstrip("-").isdigit():
            job.finished, job.exit_code = True, int(text)
        elif time.monotonic() >= job.deadline + 5:
            job.finished = True  # o timeout do wrapper já o encerrou

    @staticmethod
    def _job_view(job: _Job) -> dict[str, Any]:
        state = "stopped" if job.stopped else "finished" if job.finished else "running"
        return {
            "job_id": job.id,
            "state": state,
            "exit_code": job.exit_code,
            "command": job.command,
            "cwd": job.cwd,
            "running_s": int(time.monotonic() - job.started),
        }

    async def start_job(
        self, *, user_id: str, command: str, cwd: str | None, workspace: Path, policy: TerminalPolicy
    ) -> dict[str, Any]:
        for job in [j for j in self._jobs.values() if j.user_id == user_id and j.live()]:
            await self._refresh(job)
        live = [j for j in self._jobs.values() if j.user_id == user_id and j.live()]
        if len(live) >= policy.max_jobs:
            raise SandboxBusy(
                f"limit of {policy.max_jobs} running job(s) reached — stop one with "
                "terminal_job action=stop"
            )
        await self._ensure_container(user_id, workspace, policy)
        job_id = uuid.uuid4().hex[:12]
        workdir = cwd or WORKSPACE
        wrapper = (
            f"mkdir -p {JOBS_DIR}; "
            f"timeout -k 2 {int(policy.job_timeout_s)} sh -c \"$NEXUS_JOB_CMD\" "
            f">{JOBS_DIR}/{job_id}.log 2>&1; echo $? >{JOBS_DIR}/{job_id}.exit"
        )
        rc, _, err = await self._docker(
            "exec", "-d", "-w", workdir,
            "-e", f"NEXUS_OP=job-{job_id}", "-e", f"NEXUS_JOB_CMD={command}",
            self.container_name(user_id), "sh", "-c", wrapper, timeout=20,
        )
        if rc != 0:
            raise SandboxUnavailable(
                "could not start the job: " + err.decode("utf-8", "replace")[:300]
            )
        now = time.monotonic()
        job = _Job(job_id, user_id, command, workdir, now, now + policy.job_timeout_s)
        self._jobs[job_id] = job
        self._last_used[user_id] = now
        return self._job_view(job)

    async def list_jobs(self, user_id: str) -> list[dict[str, Any]]:
        views = []
        for job in [j for j in self._jobs.values() if j.user_id == user_id]:
            await self._refresh(job)
            views.append(self._job_view(job))
        return views

    async def job_logs(
        self, user_id: str, job_id: str, since: int = 0, max_bytes: int = JOB_LOG_MAX
    ) -> dict[str, Any]:
        job = self._own_job(user_id, job_id)
        since = max(0, int(since))
        max_bytes = max(1, min(int(max_bytes), JOB_LOG_MAX))
        rc, out, _ = await self._docker(
            "exec", self.container_name(user_id), "sh", "-c",
            f"tail -c +{since + 1} {JOBS_DIR}/{job.id}.log 2>/dev/null | head -c {max_bytes}",
            timeout=15,
        )
        await self._refresh(job)
        self._last_used[user_id] = time.monotonic()
        return {
            **self._job_view(job),
            "output": out.decode("utf-8", "replace") if rc == 0 else "",
            "next_since": since + (len(out) if rc == 0 else 0),
        }

    async def stop_job(self, user_id: str, job_id: str) -> dict[str, Any]:
        job = self._own_job(user_id, job_id)
        await self._refresh(job)
        if not job.finished:
            job.stopped = True
            await self._kill(user_id, f"job-{job.id}")
        return self._job_view(job)

    # --- manutenção -----------------------------------------------------
    async def sweep(self) -> list[str]:
        """Remove contêineres ociosos (o workspace persiste no disco)."""
        now = time.monotonic()
        gone: list[str] = []
        for user_id, last in list(self._last_used.items()):
            busy = any(u == user_id for u in self._inflight.values()) or any(
                j.user_id == user_id and j.live() for j in self._jobs.values()
            )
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
        for jid in [j.id for j in self._jobs.values() if j.user_id == user_id]:
            self._jobs.pop(jid, None)
        if self._egress_tokens.pop(user_id, None) is not None:
            self._allow_of.pop(user_id, None)
            self._rewrite_rules()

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
        if self._egress_up:
            with contextlib.suppress(Exception):
                await self._docker("rm", "-f", EGRESS_NAME, timeout=30)
            self._egress_up = False
