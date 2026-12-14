"""WorkerSupervisor — spawn on-demand, single-flight, token efêmero,
graceful drain, evicção idle + LRU (invariantes nº 6 e nº 9).

IPC gateway↔worker é UDS por usuário (nunca porta TCP): o worker sobe o app
nexus completo (HOME redirecionado) escutando em `<data>/ipc/<uid>.sock`;
o gateway proxya HTTP/SSE por esse socket.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import subprocess
import sys
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from platform_core.secrets import platform_env_name

from .config import PlatformConfig
from .db import PlatformStore

log = logging.getLogger(__name__)

# §14.1 — capability tags the worker's skill catalog understands. The satellite
# is a plan permission (`can_satellite`); a skill tagged `requires: satellite`
# enters the catalog but does not run until this says otherwise.
SATELLITE_CAPABILITY = "satellite"

# §14.1 (live) — a spawn-scoped env cannot change while the worker runs, so the
# capability decision is also persisted here and re-read lazily by the worker
# (``availability.capability_state``). The supervisor rewrites it whenever the
# relay says a device connected or disconnected, so a satellite that connects
# mid-session flips the skill to available on the next turn — no respawn.
CAPABILITY_STATE_FILE = "capability-state.json"


def plan_flags(plan: dict[str, Any] | None) -> dict[str, Any]:
    """Decode ``plans.flags_json`` (absent/malformed → empty flags)."""
    raw = plan.get("flags_json") if plan else None
    if not raw:
        return {}
    with contextlib.suppress(Exception):
        flags = json.loads(str(raw))
        if isinstance(flags, dict):
            return flags
    return {}


def capability_env(
    plan: dict[str, Any] | None,
    *,
    satellite_connected: bool,
    bridge_enabled: bool,
) -> dict[str, str]:
    """Env describing which capabilities this worker may offer (§14.1).

    The core never probes the satellite — the gateway knows the entitlement and
    the relay state, so it declares the answer (and the reason the agent should
    relay) at spawn time. ``NEXUS_PLATFORM_CAPABILITIES`` is always present, so
    an empty value unambiguously means "none", never "host did not say".
    """
    if plan_flags(plan).get("can_satellite") is False:
        reason = "needs the satellite app, which is not enabled on this plan — ask your admin"
    elif not bridge_enabled:
        reason = "needs the satellite app — local tool execution is disabled on this server"
    elif not satellite_connected:
        reason = (
            "needs the satellite app — no computer of yours is connected yet. "
            "Offer to connect one instead of retrying the work here."
        )
    else:
        return {"NEXUS_PLATFORM_CAPABILITIES": SATELLITE_CAPABILITY}
    return {
        "NEXUS_PLATFORM_CAPABILITIES": "",
        "NEXUS_PLATFORM_CAPABILITY_REASONS": json.dumps(
            {SATELLITE_CAPABILITY: reason}, ensure_ascii=False
        ),
    }


def capability_state_path(user_home: str | Path) -> Path:
    """Where the live capability state lives inside a worker's home."""
    return Path(user_home) / ".nexus-platform" / CAPABILITY_STATE_FILE


def write_capability_state(path: Path, env: dict[str, str]) -> Path:
    """Persist the spawn-decision capability env as JSON the worker re-reads.

    Atomic replace so a worker reading mid-write never sees half a document.
    Failure is logged by the caller — a stale file degrades to the spawn env,
    which is the same answer it gave before (§14.1 keeps working).
    """
    payload = {
        "capabilities": [
            part.strip()
            for part in (env.get("NEXUS_PLATFORM_CAPABILITIES") or "").split(",")
            if part.strip()
        ],
        "reasons": json.loads(env.get("NEXUS_PLATFORM_CAPABILITY_REASONS") or "{}"),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


@dataclass
class WorkerHandle:
    user_id: str
    proc: subprocess.Popen[bytes]
    token: str
    uds_path: str
    log_path: str
    client: httpx.AsyncClient
    started_at: float
    last_active: float = field(default_factory=time.monotonic)
    active_streams: int = 0


class WorkerSupervisor:
    def __init__(
        self,
        config: PlatformConfig,
        store: PlatformStore,
        *,
        satellite_status: Callable[[str], bool] | None = None,
    ) -> None:
        self._config = config
        self._store = store
        # Injetado pelo app: ``relay_hub.user_devices_connected`` → bool.
        # Ausente = nenhum satélite (worker nunca declara a capability).
        self._satellite_status = satellite_status
        self._locks: dict[str, asyncio.Lock] = {}
        self._workers: dict[str, WorkerHandle] = {}
        self._sweep_task: asyncio.Task | None = None

    # --- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        self._reap_orphans()
        self._sweep_task = asyncio.create_task(self._sweep_loop())

    async def shutdown(self) -> None:
        if self._sweep_task:
            self._sweep_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sweep_task
        for handle in list(self._workers.values()):
            await self._terminate(handle)

    # --- spawn / ensure ------------------------------------------------------
    async def ensure(self, user_id: str) -> WorkerHandle:
        handle = self._workers.get(user_id)
        if handle and handle.proc.poll() is None:
            return handle
        if handle:
            await self._cleanup(handle)
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        async with lock:  # single-flight por user_id
            handle = self._workers.get(user_id)
            if handle and handle.proc.poll() is None:
                return handle
            return await self._spawn(user_id)

    def _sync_org_skills(self, user_id: str, home_path: str) -> None:
        """Materializa skills org concedidas no home do usuário (§7).

        Concedida nova/atualizada ⇒ copia; revogada ⇒ remove (sync seguinte).
        Skills authored pelo usuário nunca são tocadas (só nomes org).
        """
        import shutil

        org_dir = self._config.data_dir / "org-skills"
        if not org_dir.exists():
            return
        granted = set(self._store.granted_skills(user_id))
        user_skills = Path(home_path) / ".nexus-platform" / "skills"
        user_skills.mkdir(parents=True, exist_ok=True)
        for skill_dir in org_dir.iterdir():
            if not skill_dir.is_dir():
                continue
            dst = user_skills / skill_dir.name
            if skill_dir.name in granted:
                src_md = skill_dir / "SKILL.md"
                dst_md = dst / "SKILL.md"
                needs = not dst.exists() or not dst_md.exists()
                if not needs and src_md.exists():
                    needs = src_md.read_text(encoding="utf-8") != dst_md.read_text(encoding="utf-8")
                if needs:
                    if dst.exists():
                        shutil.rmtree(dst)
                    shutil.copytree(skill_dir, dst)
            elif dst.exists():
                shutil.rmtree(dst)

    def _capability_env(self, user_id: str, user: dict[str, Any]) -> dict[str, str]:
        """§14.1 — capabilities this worker may offer (plan + relay + bridge)."""
        plan = self._store.get_plan(str(user.get("plan_id") or ""))
        connected = bool(self._satellite_status and self._satellite_status(user_id))
        return capability_env(
            plan,
            satellite_connected=connected,
            bridge_enabled=bool(self._config.bridge_tools),
        )

    def refresh_capability_state(self, user_id: str) -> None:
        """Rewrite a running worker's live capability state (relay hook).

        Called when the user's satellite connects or disconnects. The worker
        holds its env from the spawn, so the file is the only channel that can
        change under it; the next turn's catalog read picks it up. Best-effort:
        no worker, unknown user or an IO error must never break the relay.
        """
        try:
            user = self._store.get_user(user_id)
            if not user:
                return
            path = capability_state_path(user["home_path"])
            if not path.parent.is_dir():
                return  # worker nunca subiu — o próximo spawn grava
            write_capability_state(path, self._capability_env(user_id, user))
        except Exception:
            log.exception("capabilities: falha ao atualizar o estado vivo (user %s)", user_id)

    async def _spawn(self, user_id: str) -> WorkerHandle:
        user = self._store.get_user(user_id)
        if not user:
            raise RuntimeError(f"unknown user {user_id!r}")
        self._config.ipc_dir.mkdir(parents=True, exist_ok=True)
        self._config.socket_dir.mkdir(parents=True, exist_ok=True)
        uds_path = str(self._config.socket_dir / f"{user_id}.sock")
        log_path = str(self._config.ipc_dir / f"{user_id}.log")
        pid_path = Path(self._config.ipc_dir / f"{user_id}.pid")
        Path(uds_path).unlink(missing_ok=True)
        token = os.urandom(32).hex()  # efêmero — morre com a evicção
        env = os.environ.copy()
        env.update(
            {
                "HOME": str(user["home_path"]),
                "NEXUS_USER_ID": user_id,
                "NEXUS_USER_HOME": str(user["home_path"]),
                "NEXUS_INSTANCE_TOKEN": token,
                "NEXUS_GATEWAY_IPC": uds_path,
                "NEXUS_LLM_BASE_URL": f"{self._config.gateway_base_url}/internal/llm/v1",
                "NEXUS_LLM_API_KEY": token,
                "NEXUS_LLM_MODEL": self._config.default_model or "platform-default",
                "NEXUS_DISABLE_VAULT_WATCH": "1",
                "NEXUS_DISABLE_OCR": "1",
                "NEXUS_SKILLS_SKIP_VENV": "1",
                "NEXUS_HEADLESS_BOOT": "1",
                # Modelos (HF/fastembed/spaCy) são recursos de HOST — cache
                # compartilhado, não re-download por usuário (invariante nº 2
                # em espírito: infra no control plane, não no home do usuário)
                "HF_HOME": str(self._config.cache_dir / "huggingface"),
                "XDG_CACHE_HOME": str(self._config.cache_dir / "xdg"),
                "NEXUS_PLATFORM_IPC_DIR": str(self._config.ipc_dir),
                "NEXUS_PLATFORM_GATEWAY_URL": self._config.gateway_base_url,
                # Seam de plataforma: usuário = master do próprio worker
                # (libera bot_config/teams/session_dispatch — coordinator_tools)
                "NEXUS_PLATFORM_MASTER": "1",
            }
        )
        if self._config.seed_skills:
            # Semeia só as builtin listadas — deployment enxuto (revisão do
            # owner); unset semeia todas (padrão do nexus local).
            env["NEXUS_SKILLS_SEED_ONLY"] = self._config.seed_skills
        if self._config.bridge_tools:
            # Tools locais que o worker expõe como PROXY STUBS (dispatch pelo
            # bridge até o satélite). Vazio = desligado (invariante nº 1).
            env["NEXUS_PLATFORM_BRIDGE_TOOLS"] = ",".join(self._config.bridge_tools)
        # §14.1 — capability tags: o catálogo do worker marca `requires:
        # satellite` como indisponível quando o plano não permite, o bridge está
        # desligado ou nenhum satélite do usuário está conectado (o agente
        # responde com graça em vez de tomar "tool not found").
        env.update(self._capability_env(user_id, user))
        state_path = capability_state_path(user["home_path"])
        try:
            write_capability_state(state_path, env)
        except Exception:  # estado vivo é otimização — o env do spawn basta
            log.exception("capabilities: falha ao gravar o estado vivo (user %s)", user_id)
        env["NEXUS_PLATFORM_CAPABILITY_STATE"] = str(state_path)
        # §7.1 — credenciais de serviço: resolve o SET ENTITULADO (privadas do
        # usuário ∪ org concedidas a ele/plano ∪ org concedidas a skills) e
        # injeta no env, memory-only, por NOME. Valores nunca cruzam API de
        # cliente (invariante nº 15); revogação vale no próximo spawn.
        try:
            user_row = self._store.get_user(user_id)
            if user_row is not None:
                # mesmo segredo do auth (jwt_secret no data_dir) — a chave
                # Fernet de credenciais deriva dele, igual no gateway.
                from .security import fernet_for

                secret = (Path(self._config.data_dir) / "jwt_secret").read_text(
                    encoding="utf-8"
                ).strip()
                f = fernet_for(secret)
                for cred in self._store.resolve_credentials_for_user(user_row):
                    # nome → env var é contrato único no core (`env_key`), o
                    # mesmo que o `$NAME` das skills resolve no worker.
                    env_name = platform_env_name(str(cred["name"]))
                    env[env_name] = f.decrypt(cred["value_enc"].encode("utf-8")).decode("utf-8")
        except Exception:
            log.exception("credenciais: falha na injeção do spawn (user %s)", user_id)
        self._sync_org_skills(user_id, str(user["home_path"]))
        self._config.cache_dir.mkdir(parents=True, exist_ok=True)
        log_file = open(log_path, "wb")  # noqa: SIM115 — vive enquanto o worker vive
        proc = subprocess.Popen(
            [sys.executable, "-m", "nexus_platform_worker"],
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            cwd=str(Path(__file__).resolve().parents[3]),
        )
        pid_path.write_text(str(proc.pid), encoding="utf-8")
        handle = WorkerHandle(
            user_id=user_id,
            proc=proc,
            token=token,
            uds_path=uds_path,
            log_path=log_path,
            client=self._make_client(uds_path),
            started_at=time.monotonic(),
        )
        self._workers[user_id] = handle
        await self._wait_ready(handle)
        return handle

    def _make_client(self, uds_path: str) -> httpx.AsyncClient:
        # base_url dummy: o transport UDS roteia pelo socket; sem base_url,
        # toda chamada com path relativo viraria InvalidURL (probe/proxy mortos)
        return httpx.AsyncClient(
            base_url="http://worker",
            transport=httpx.AsyncHTTPTransport(uds=uds_path),
            timeout=httpx.Timeout(600.0),
            limits=httpx.Limits(max_connections=8),
        )

    async def _wait_ready(self, handle: WorkerHandle) -> None:
        deadline = time.monotonic() + self._config.spawn_timeout_secs
        while time.monotonic() < deadline:
            if handle.proc.poll() is not None:
                tail = self._log_tail(handle)
                await self._cleanup(handle)
                raise RuntimeError(f"worker exited early (rc={handle.proc.returncode}): {tail}")
            if Path(handle.uds_path).exists():
                try:
                    resp = await handle.client.get("/health")
                    if resp.status_code == 200:
                        return
                except Exception:
                    pass
            await asyncio.sleep(0.5)
        await self._terminate(handle)
        await self._cleanup(handle)
        raise RuntimeError("worker spawn timed out")

    def _log_tail(self, handle: WorkerHandle, max_bytes: int = 2000) -> str:
        try:
            data = Path(handle.log_path).read_bytes()[-max_bytes:]
            return data.decode("utf-8", "replace")
        except Exception:
            return ""

    # --- token efêmero -------------------------------------------------------
    def get_by_token(self, token: str) -> WorkerHandle | None:
        for handle in self._workers.values():
            if secrets_eq(handle.token, token) and handle.proc.poll() is None:
                return handle
        import sys as _sys

        state = {u: h.proc.poll() for u, h in self._workers.items()}
        print(f"SUP-DEBUG get_by_token MISS: {state}", file=_sys.stderr, flush=True)
        return None

    # --- uso -----------------------------------------------------------------
    def touch(self, handle: WorkerHandle) -> None:
        handle.last_active = time.monotonic()

    # --- evicção ---------------------------------------------------------------
    async def _sweep_loop(self) -> None:
        while True:
            await asyncio.sleep(self._config.sweep_secs)
            try:
                await self._sweep_once()
            except Exception:
                continue

    async def _sweep_once(self) -> None:
        now = time.monotonic()
        # limpa workers mortos
        for user_id, handle in list(self._workers.items()):
            if handle.proc.poll() is not None:
                await self._cleanup(handle)
        # reaper periódico: workers órfãos de gateways mortos (pid files sem
        # handle registrado) — não deixa acumular processos entre reinícios
        for pid_file in self._config.ipc_dir.glob("*.pid"):
            uid = pid_file.stem
            if uid in self._locks:
                continue  # spawn em voo — não matar
            with contextlib.suppress(Exception):
                pid = int(pid_file.read_text(encoding="utf-8").strip())
                if pid not in {h.proc.pid for h in self._workers.values()}:
                    os.kill(pid, signal.SIGTERM)
                    pid_file.unlink(missing_ok=True)
        # evicção idle com graceful drain
        # evicção idle com graceful drain
        for user_id, handle in list(self._workers.items()):
            idle = now - handle.last_active
            if idle < self._config.worker_idle_secs or handle.active_streams > 0:
                continue
            if await self._busy_with_turn(handle):
                continue
            await self._terminate(handle)
            await self._cleanup(handle)
        # teto global + LRU
        excess = len(self._workers) - self._config.worker_cap
        if excess > 0:
            by_lru = sorted(
                self._workers.values(),
                key=lambda h: h.last_active,
            )
            for handle in by_lru[:excess]:
                if handle.active_streams > 0:
                    continue
                if await self._busy_with_turn(handle):
                    continue
                await self._terminate(handle)
                await self._cleanup(handle)

    async def _busy_with_turn(self, handle: WorkerHandle) -> bool:
        """Turno ativo em voo ⇒ não evicta (graceful drain)."""
        try:
            resp = await handle.client.get(
                "/sessions", params={"limit": 10}, timeout=5.0
            )
            sessions = resp.json() if resp.status_code == 200 else []
            if isinstance(sessions, dict):
                sessions = sessions.get("sessions", [])
            for session in sessions[:10]:
                sid = session.get("id") if isinstance(session, dict) else None
                if not sid:
                    continue
                active = await handle.client.get(
                    f"/chat/{urllib.parse.quote(str(sid))}/turn/active", timeout=5.0
                )
                if active.status_code == 200:
                    data = active.json()
                    if isinstance(data, dict) and data.get("active"):
                        return True
        except Exception:
            return True  # sem sinal ⇒ lado seguro: não evicta
        return False

    async def _terminate(self, handle: WorkerHandle) -> None:
        if handle.proc.poll() is None:
            send_signal = getattr(handle.proc, "send_signal", None)
            if callable(send_signal):
                with contextlib.suppress(ProcessLookupError):
                    send_signal(signal.SIGTERM)
            for _ in range(100):  # drain timeout ~10s
                if handle.proc.poll() is not None:
                    break
                await asyncio.sleep(0.1)
            if handle.proc.poll() is None:
                kill = getattr(handle.proc, "kill", None)
                if callable(kill):
                    with contextlib.suppress(ProcessLookupError):
                        kill()
                    with contextlib.suppress(KeyboardInterrupt):
                        handle.proc.wait(timeout=5)
        with contextlib.suppress(Exception):
            await handle.client.aclose()

    async def _cleanup(self, handle: WorkerHandle) -> None:
        import sys as _sys

        poll = handle.proc.poll()
        print(
            f"SUP-DEBUG cleanup user={handle.user_id} pid={handle.proc.pid} poll={poll}",
            file=_sys.stderr,
            flush=True,
        )
        self._workers.pop(handle.user_id, None)
        self._locks.pop(handle.user_id, None)  # token efêmero morre aqui
        Path(handle.uds_path).unlink(missing_ok=True)
        Path(self._config.ipc_dir / f"{handle.user_id}.pid").unlink(missing_ok=True)

    def _reap_orphans(self) -> None:
        """Gateway reiniciou ⇒ workers antigos ficaram órfãos (tokens perdidos)."""
        ipc = self._config.ipc_dir
        if not ipc.exists():
            return
        for pid_file in ipc.glob("*.pid"):
            with contextlib.suppress(Exception):
                pid = int(pid_file.read_text(encoding="utf-8").strip())
                os.kill(pid, signal.SIGTERM)
            pid_file.unlink(missing_ok=True)
        for sock in ipc.glob("*.sock"):
            sock.unlink(missing_ok=True)

    # --- admin -----------------------------------------------------------------
    def status(self) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        now = time.monotonic()
        for user_id, handle in self._workers.items():
            out.append(
                {
                    "user_id": user_id,
                    "pid": handle.proc.pid,
                    "alive": handle.proc.poll() is None,
                    "uds": handle.uds_path,
                    "idle_secs": round(now - handle.last_active, 1),
                    "active_streams": handle.active_streams,
                }
            )
        return out


def secrets_eq(a: str, b: str) -> bool:
    import hmac

    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _json_dumps(value: object) -> str:
    return json.dumps(value)
