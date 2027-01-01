# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Terminal on the server — per-user sandbox managed by the gateway.

The ``terminal`` NEVER runs in the worker process (invariant no. 1, amended):
workers share the gateway UID and would read the control plane
database/keys. When the user has no connected satellite and the plan allows
``can_server_terminal``, the gateway runs the command in a long-lived
per-user container, with a single bind mount (``<home>/terminal-workspace``).

Container security contract (all flags below are mandatory):

* non-root user, ``--cap-drop ALL``, ``no-new-privileges``;
* read-only rootfs + ``tmpfs`` on ``/tmp``;
* CPU, memory and process limits coming from the plan;
* network disabled by default (``--network none``);
* no Docker socket, no creds, no provider keys.

All Docker interaction goes through an injectable function (``docker``),
so tests cover the design without a daemon. The isolation test with
real Docker lives in ``tests/test_terminal_sandbox_integration.py``.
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
from .sandbox_secrets import StreamMask, mask

log = logging.getLogger(__name__)

CONTAINER_PREFIX = "nexus-term-"
WORKSPACE = "/workspace"
DEFAULT_IMAGE = "nexus-terminal:latest"
EGRESS_NET = "nexus-term-internal"  # --internal network: no route to the outside
EGRESS_NAME = "nexus-term-egress"  # proxy sidecar (Docker DNS on the internal network)
EGRESS_PORT = 3128

# Inline output per stream; above this the gateway writes the full text to the
# tool-cache of the user's vault and returns only the pointer (bridge §6.4).
INLINE_LIMIT = 16_000
SPILL_LIMIT = 8_000_000  # hard cutoff for what fits in memory/disk per stream

_USER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")
JOBS_DIR = f"{WORKSPACE}/.nexus-jobs"
JOB_LOG_MAX = 64_000  # bytes returned per logs call

DockerFn = Callable[..., Awaitable[tuple[int, bytes, bytes]]]
# on_chunk("stdout"|"stderr", bytes) — called for each chunk read (<= CHUNK_MAX)
ChunkFn = Callable[[str, bytes], None]
CHUNK_MAX = 256 * 1024  # bridge-protocol §6.4: tool_progress <= 256 KiB per chunk


@dataclass(frozen=True)
class TerminalPolicy:
    """Effective limits of a user (coming from the plan, with sane defaults)."""

    cpu: float = 1.0
    mem_mb: int = 512
    timeout_s: int = 120
    network: bool = False
    max_concurrent: int = 2
    pids: int = 256
    max_jobs: int = 0  # 0 = long-running jobs disabled (opt-in per plan)
    egress_allow: tuple[str, ...] = ()  # non-empty ⇒ network FILTERED by this proxy
    job_timeout_s: int = 3600
    disk_mb: int = 1024  # /workspace quota; 0 = no quota


def terminal_policy(plan: dict[str, Any] | None) -> TerminalPolicy | None:
    """``None`` when the plan does NOT allow the terminal on the server (default)."""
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
    """Bytes used under ``root`` (symlinks not followed; hardlinks counted once).

    ``stop_after`` stops the scan once the total exceeds the limit — to
    check a quota we do not need the exact size of a giant workspace.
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
    """Docker missing/not working — the terminal on the server is unavailable."""


class SandboxBusy(RuntimeError):
    """The user's concurrent-command limit was reached."""


async def _real_docker(
    docker_bin: str, *args: str, timeout: float | None = None,
    env: dict[str, str] | None = None, stdin: bytes | None = None
) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        docker_bin,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL if stdin is None else asyncio.subprocess.PIPE,
        env={**os.environ, **env} if env else None,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout=timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()
        raise
    return proc.returncode if proc.returncode is not None else -1, out, err


async def _real_docker_stream(
    docker_bin: str, *args: str, timeout: float | None = None,
    env: dict[str, str] | None = None, on_chunk: ChunkFn | None = None
) -> tuple[int, bytes, bytes]:
    """Like ``_real_docker``, but delivers the output in chunks as it arrives.

    Accumulates (up to SPILL_LIMIT per stream, the rest is discarded but drained) so
    the final result stays identical to that of the non-streaming path.
    """
    proc = await asyncio.create_subprocess_exec(
        docker_bin,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,
        env={**os.environ, **env} if env else None,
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
                with contextlib.suppress(Exception):  # a bad sink never takes the command down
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
    deadline: float  # the wrapper `timeout` guarantees it is over after this
    finished: bool = False
    stopped: bool = False
    exit_code: int | None = None
    creds: dict[str, str] = field(default_factory=dict)  # masked in the logs

    def live(self) -> bool:
        return not (self.finished or self.stopped) and time.monotonic() < self.deadline + 5


class TerminalSandbox:
    """Container lifecycle + command execution."""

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
        # Streaming: with `docker` injected (tests) and no `docker_stream`, the output
        # is delivered in chunks at the end of the command (same interface, not incremental).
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
        """Docker responds and the image exists (result cached for 30 s)."""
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

    # --- container ------------------------------------------------------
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
        user: str | None = None,
    ) -> list[str]:
        """Arguments of ``docker run`` — the single source of the security posture.

        Risks to know about (documented, not changed — behaviour is plan-controlled):
        * ``terminal_network`` (``--network bridge``) is UNFILTERED egress: the container can
          reach the host LAN, other containers on the bridge and cloud metadata endpoints
          (169.254.169.254). Prefer ``terminal_egress_allow`` (proxy-filtered, internal net).
        * the per-container egress token is passed via ``-e`` (argv of the ``docker run`` call;
          briefly visible in the host process list and always via ``docker inspect`` /
          the container env). It is scoped to the proxy rule of that user and dies with the
          container, so an env-file would not remove the exposure.
        """
        # Linux: the bind mount owner is the gateway UID; Docker Desktop (macOS)
        # translates ownership on its own and rejects an arbitrary uid in some cases.
        uid_gid = user or _container_uid_gid()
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
            # stopped/old container: recreate with the CURRENT plan policy
            await self._docker("rm", "-f", name, timeout=30)
            workspace.mkdir(parents=True, exist_ok=True)
            token = None
            if policy.egress_allow:
                token = await self._provision_egress(user_id, policy)
            rc, _, err = await self._docker(
                *self.run_args(user_id, workspace, policy, token, user=await self._run_user()),
                timeout=60,
            )
            if rc != 0:
                raise SandboxUnavailable(
                    "could not start the sandbox: " + err.decode("utf-8", "replace")[:300]
                )
            self._ready.add(user_id)

    async def _run_user(self) -> str:
        """Container user that owns the gateway's files (bind mounts).

        Under rootless docker that is the container's ``0:0``; the gateway's own uid
        maps to a subuid there, which can neither write ``/workspace`` nor read the
        proxy rules. Root in the container stays capless and unprivileged on the host.
        """
        rc, out, _ = await self._docker("info", "--format", "{{.SecurityOptions}}", timeout=10)
        return "0:0" if rc == 0 and b"name=rootless" in out else _container_uid_gid()

    # --- filtered network (egress proxy with domain list) ------------------
    # `--internal` network (no route to the outside) + proxy sidecar attached to it and to the
    # bridge. The sandbox only reaches the proxy (`HTTP(S)_PROXY`, per-container token);
    # the group's domain list lives in `rules.json` (reloaded by the proxy).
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
                raise SandboxUnavailable("failed to create the internal network: " + err.decode()[:200])
        await self._docker("rm", "-f", EGRESS_NAME, timeout=30)
        # The proxy reads the gateway's 0600 rules.json: with any other uid every
        # request is denied with 407.
        proxy_user = await self._run_user()
        rc, _, err = await self._docker(
            "run", "-d", "--init", "--name", EGRESS_NAME, "--network", EGRESS_NET,
            "--user", proxy_user,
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
            raise SandboxUnavailable("failed to attach the proxy to the external network: " + err.decode()[:200])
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

    # --- execution -------------------------------------------------------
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
        creds: dict[str, str] | None = None,
        stdin: bytes | None = None,  # not combined with on_chunk
    ) -> ExecResult:
        creds = creds or {}
        # `-e NAME` without a value: docker copies it from the client's env, so the
        # value never shows up in the host process list.
        secret_flags = [arg for name in creds for arg in ("-e", name)]
        secret_env: dict[str, Any] = {"env": creds} if creds else {}
        stream_mask = StreamMask(creds, on_chunk) if creds and on_chunk is not None else None
        sem = self._sems.setdefault(user_id, asyncio.Semaphore(policy.max_concurrent))
        if sem.locked():
            raise SandboxBusy("too many commands running — wait for one to finish")
        async with sem:
            await self._ensure_container(user_id, workspace, policy)
            self._sync_rules(user_id, policy)  # a change in the list applies on the very next command
            self._last_used[user_id] = time.monotonic()
            self._inflight[op_id] = user_id
            name = self.container_name(user_id)
            timeout_s = max(1, min(int(timeout_s), policy.timeout_s))
            workdir = cwd or WORKSPACE
            # coreutils `timeout` kills the tree INSIDE the container (killing the
            # `docker exec` client would not kill the process). The op_id in the env
            # allows cancellation by scanning /proc.
            argv = [
                "exec", "-i", "-w", workdir,
                "-e", f"NEXUS_OP={op_id}",
                *secret_flags,
                name, "timeout", "-k", "2", str(timeout_s), "sh", "-c", command,
            ]
            started = time.monotonic()
            try:
                if on_chunk is not None:
                    rc, out, err = await self._docker_stream(
                        *argv, timeout=timeout_s + 15, on_chunk=stream_mask or on_chunk,
                        **secret_env,
                    )
                    if stream_mask is not None:
                        stream_mask.flush()
                else:
                    stdin_kw: dict[str, Any] = {} if stdin is None else {"stdin": stdin}
                    rc, out, err = await self._docker(
                        *argv, timeout=timeout_s + 15, **secret_env, **stdin_kw
                    )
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
            return self._finish(
                op_id, rc, mask(out, creds), mask(err, creds), duration, spill_dir, timeout_s
            )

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
        # an error from docker exec itself (nonexistent cwd etc.) exits with 126/127/1 and
        # a daemon message on stderr — passed through, without echoing anything internal.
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
            log.exception("terminal: failed to write the spill of %s", name)
            return None

    async def cancel(self, op_id: str) -> None:
        """Kills the command process by scanning /proc (env NEXUS_OP)."""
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

    # --- long-running jobs (dev server, watcher) -------------------------
    # Detached from the `docker exec` client (`exec -d`): they keep running while
    # the gateway/worker/turn come and go, and can be reattached by `job_id`.
    # In-memory gateway state: jobs die with the container (eviction by
    # inactivity is deferred while a job is alive; restarting the gateway ends them).
    # The log is read INSIDE the container (`docker exec tail`), never by the host:
    # the sandbox could swap the file for a symlink to a host file.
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
            job.finished = True  # the wrapper timeout already ended it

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
        self, *, user_id: str, command: str, cwd: str | None, workspace: Path, policy: TerminalPolicy,
        creds: dict[str, str] | None = None,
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
        creds = creds or {}
        rc, _, err = await self._docker(
            "exec", "-d", "-w", workdir,
            "-e", f"NEXUS_OP=job-{job_id}", "-e", f"NEXUS_JOB_CMD={command}",
            *[arg for name in creds for arg in ("-e", name)],
            self.container_name(user_id), "sh", "-c", wrapper, timeout=20,
            **({"env": creds} if creds else {}),
        )
        if rc != 0:
            raise SandboxUnavailable(
                "could not start the job: " + err.decode("utf-8", "replace")[:300]
            )
        now = time.monotonic()
        job = _Job(job_id, user_id, command, workdir, now, now + policy.job_timeout_s)
        job.creds = creds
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
            "output": mask(out, job.creds).decode("utf-8", "replace") if rc == 0 else "",
            "next_since": since + (len(out) if rc == 0 else 0),
        }

    async def stop_job(self, user_id: str, job_id: str) -> dict[str, Any]:
        job = self._own_job(user_id, job_id)
        await self._refresh(job)
        if not job.finished:
            job.stopped = True
            await self._kill(user_id, f"job-{job.id}")
        return self._job_view(job)

    # --- maintenance -----------------------------------------------------
    async def sweep(self) -> list[str]:
        """Removes idle containers (the workspace persists on disk)."""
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
        """At gateway boot: removes containers from a previous run."""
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
