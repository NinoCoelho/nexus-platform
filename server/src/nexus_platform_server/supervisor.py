# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""WorkerSupervisor — spawn on-demand, single-flight, token efêmero,
graceful drain, evicção idle + LRU (invariantes nº 6 e nº 9).

IPC gateway↔worker é UDS por usuário (nunca porta TCP): o worker sobe o app
nexus completo (HOME redirecionado) escutando em `<data>/ipc/<uid>.sock`;
o gateway proxya HTTP/SSE por esse socket.

A montagem do env do spawn, as capabilities do plano (§14.1), as credenciais
entituladas (§7.1), as skills org (§7) e o handle/readiness do processo vivem
em módulos irmãos: `spawn_env`, `capabilities`, `org_skills` e
`worker_handle`. Aqui fica a política de processo: quando nascer, quando
morrer, o que nunca pode ficar órfão.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .capabilities import (  # re-export: contrato público do supervisor
    SATELLITE_CAPABILITY,
    capability_env,
    capability_state_path,
    plan_flags,
    write_capability_state,
)
from .config import PlatformConfig
from .db import PlatformStore
from .org_skills import sync_org_skills
from .orphans import reap_orphans, reap_stray_pid_files
from .spawn_env import build_worker_env, capability_snapshot, entitled_credential_values, host_state
from .worker_handle import WorkerHandle, busy_with_turn, make_client, wait_ready

log = logging.getLogger(__name__)

__all__ = [
    "SATELLITE_CAPABILITY",
    "WorkerHandle",
    "WorkerSupervisor",
    "capability_env",
    "capability_state_path",
    "plan_flags",
    "secrets_eq",
    "write_capability_state",
]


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
        reap_orphans(self._config.ipc_dir)
        self._sweep_task = asyncio.create_task(self._sweep_loop())

    async def shutdown(self) -> None:
        if self._sweep_task:
            self._sweep_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sweep_task
        for handle in list(self._workers.values()):
            await self._terminate(handle)

    def _cred_fingerprint(self, user_id: str) -> str | None:
        """Impressão barata do set entitulado (id + updated_at), sem decifrar."""
        user = self._store.get_user(user_id)
        if user is None:
            return None
        rows = self._store.resolve_credentials_for_user(user)
        stamp = "|".join(sorted(f"{r['id']}:{r['updated_at']}" for r in rows))
        return hashlib.sha256(stamp.encode("utf-8")).hexdigest()

    async def _reconcile_credentials(self, handle: WorkerHandle) -> None:
        """Mantém as credenciais em memória do worker iguais ao entitulado no banco.

        O worker é de vida longa; criar/alterar/revogar/conceder credencial depois
        do spawn chega aqui no próximo request, sem reiniciar nem gravar segredo em
        disco. Best-effort: falha é logada e o turno segue.
        """
        try:
            fp = self._cred_fingerprint(handle.user_id)
            if fp is None or fp == handle.cred_fingerprint:
                return
            values = entitled_credential_values(self._config, self._store, handle.user_id)
            resp = await handle.client.put("/internal/credentials", json={"values": values}, timeout=5.0)
            if resp.status_code == 200:
                handle.cred_fingerprint = fp
            else:
                log.warning("credenciais: push ao worker falhou (user %s): HTTP %s", handle.user_id, resp.status_code)
        except Exception:
            log.exception("credenciais: falha ao sincronizar o worker (user %s)", handle.user_id)

    # --- spawn / ensure ------------------------------------------------------
    async def ensure(self, user_id: str) -> WorkerHandle:
        handle = self._workers.get(user_id)
        if handle and handle.ready and handle.proc.poll() is None:
            await self._reconcile_credentials(handle)
            return handle
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        async with lock:  # single-flight por user_id
            handle = self._workers.get(user_id)
            if handle and handle.proc.poll() is None:
                return handle
            if handle:
                # Cleanup de handle morto DENTRO do single-flight: fora dele,
                # corrida com o sweep (terminate→await→cleanup) apagava o
                # registro do worker recém-spawnado — o modo 401 do flake do
                # test_worker_idle_eviction.
                await self._cleanup(handle)
            return await self._spawn(user_id)

    def _capability_env(self, user_id: str, user: dict[str, Any]) -> dict[str, str]:
        """§14.1 — capabilities this worker may offer (plan + relay + bridge)."""
        env, _disabled = capability_snapshot(
            self._config, self._store, user_id, user, self._satellite_status
        )
        return env

    def refresh_capability_state(self, user_id: str) -> None:
        """Rewrite a running worker's live capability state (relay hook, API).

        Called when the user's satellite connects/disconnects AND when a skill
        override changes (§14.1): both live facts ride the same file. The
        worker holds its env from the spawn, so the file is the only channel
        that can change under it; the next turn's catalog read picks it up.
        Best-effort: no worker, unknown user or an IO error must never break
        the relay.
        """
        try:
            user = self._store.get_user(user_id)
            if not user:
                return
            path = capability_state_path(user["home_path"])
            if not path.parent.is_dir():
                return  # worker nunca subiu — o próximo spawn grava
            env, disabled = capability_snapshot(
                self._config, self._store, user_id, user, self._satellite_status
            )
            write_capability_state(
                path, env, disabled_skills=disabled, extra=host_state(self._store, user)
            )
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
        # antes do env: se algo mudar durante o spawn, o próximo ensure() reconcilia
        cred_fp = self._cred_fingerprint(user_id)
        env = build_worker_env(
            self._config,
            self._store,
            user_id,
            user,
            uds_path=uds_path,
            token=token,
            satellite_status=self._satellite_status,
        )
        sync_org_skills(self._config, self._store, user_id, str(user["home_path"]))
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
            client=make_client(uds_path),
            started_at=time.monotonic(),
            cred_fingerprint=cred_fp,
        )
        self._workers[user_id] = handle
        try:
            await wait_ready(handle, self._config.spawn_timeout_secs)
        except RuntimeError:
            # Mesmos dois caminhos de antes: saída cedo (já morto → só cleanup)
            # e timeout (vivo → terminate antes de cleanup). Sem worker servindo
            # turnos meio pronto, jamais.
            if handle.proc.poll() is None:
                await self._terminate(handle)
            await self._cleanup(handle)
            raise
        handle.ready = True
        return handle

    # --- token efêmero -------------------------------------------------------
    def get_by_token(self, token: str) -> WorkerHandle | None:
        for handle in self._workers.values():
            if secrets_eq(handle.token, token) and handle.proc.poll() is None:
                return handle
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
        reap_stray_pid_files(
            self._config.ipc_dir,
            live_pids={h.proc.pid for h in self._workers.values()},
            in_flight=set(self._locks),
        )
        # evicção idle com graceful drain
        keep: set[str] | None = None  # donos de dashboard publicado (lazy, 1 consulta/varredura)
        for user_id, handle in list(self._workers.items()):
            idle = now - handle.last_active
            if idle < self._config.worker_idle_secs or handle.active_streams > 0:
                continue
            if self._config.keep_alive_published_dashboards:
                if keep is None:
                    keep = self._published_owners()
                if user_id in keep:
                    continue  # o worker do dono reconstrói o snapshot das TVs
            if await busy_with_turn(handle):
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
                if self._config.keep_alive_published_dashboards and handle.user_id in (
                    self._published_owners()
                ):
                    log.warning(
                        "teto de workers (%s) estourado: derrubando worker de %s mesmo com"
                        " dashboard publicado (snapshot ficará congelado até o próximo uso)",
                        self._config.worker_cap, handle.user_id,
                    )
                if await busy_with_turn(handle):
                    continue
                await self._terminate(handle)
                await self._cleanup(handle)

    def _published_owners(self) -> set[str]:
        try:
            return self._store.published_dashboard_owners()
        except Exception:
            log.exception("keep-alive: falha ao consultar dashboards publicados")
            return set()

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
        """Remove o handle morto — idempotente e ciente de identidade.

        O sweep pode levar segundos entre `_terminate` (o drain cede o loop) e
        o cleanup: nesse meio-tempo um `ensure` pode limpar o mesmo handle e
        registrar um worker NOVO sob o mesmo uds/pid path. Cleanup de handle
        velho NUNCA apaga o registro/caminhos do novo (flake
        test_worker_idle_eviction, modos 401/402). O lock só é descartado
        quando este handle é o atual e nenhum spawn o segura.
        """
        if self._workers.get(handle.user_id) is not handle:
            return  # outro spawn é o atual — nada deste handle é apagado
        self._workers.pop(handle.user_id, None)
        Path(handle.uds_path).unlink(missing_ok=True)
        Path(self._config.ipc_dir / f"{handle.user_id}.pid").unlink(missing_ok=True)
        lock = self._locks.get(handle.user_id)
        if lock is not None and not lock.locked():
            self._locks.pop(handle.user_id, None)

    # --- admin -----------------------------------------------------------------
    async def restart(self, user_id: str, *, force: bool = False) -> str:
        """Encerra o worker do usuário; o próximo uso sobe um novo (env/flags frescos).

        Retorna ``"restarted"``, ``"not_running"`` ou ``"busy"`` (turno/stream em
        andamento e ``force`` falso — nada é encerrado).
        """
        handle = self._workers.get(user_id)
        if handle is None:
            return "not_running"
        if not force and (handle.active_streams > 0 or await busy_with_turn(handle)):
            return "busy"
        await self._terminate(handle)
        await self._cleanup(handle)
        return "restarted"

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
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
