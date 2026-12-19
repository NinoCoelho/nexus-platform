# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""WorkerHandle — a cara do processo do usuário para o control plane.

Dados vivos do worker (Popen, token efêmero, UDS, streams ativos), o client
HTTP sobre o socket unix e a sonda de prontidão do spawn. Sem política: quem
decide spawnar/evictar é o supervisor; este módulo só sabe conversar com um
worker que já existe.
"""

from __future__ import annotations

import asyncio
import subprocess
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

import httpx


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
    # True só depois do /health responder. O handle é registrado ANTES (o worker
    # chama o gateway com o token ainda no boot), então quem chega durante o spawn
    # não pode pegá-lo pela via rápida do ensure().
    ready: bool = False
    # (name, updated_at) das credenciais que o worker tem em memória — None até a 1ª reconciliação.
    cred_fingerprint: str | None = None


def make_client(uds_path: str) -> httpx.AsyncClient:
    """HTTP client roteado pelo socket unix do worker.

    base_url dummy: o transport UDS roteia pelo socket; sem base_url, toda
    chamada com path relativo viraria InvalidURL (probe/proxy mortos).
    """
    return httpx.AsyncClient(
        base_url="http://worker",
        transport=httpx.AsyncHTTPTransport(uds=uds_path),
        timeout=httpx.Timeout(600.0),
        limits=httpx.Limits(max_connections=8),
    )


async def wait_ready(handle: WorkerHandle, timeout_secs: float) -> None:
    """Bloqueia até o `/health` do worker responder, ou levanta RuntimeError.

    Dois caminhos de falha, mensagens distintas (o tail do log é a pista):
    processo morreu cedo, ou nunca ficou pronto dentro do timeout. Quem chama
    decide o cleanup — aqui não há estado do supervisor para consertar.
    """
    deadline = time.monotonic() + timeout_secs
    while time.monotonic() < deadline:
        if handle.proc.poll() is not None:
            tail = log_tail(handle)
            raise RuntimeError(f"worker exited early (rc={handle.proc.returncode}): {tail}")
        if Path(handle.uds_path).exists():
            try:
                resp = await handle.client.get("/health")
                if resp.status_code == 200:
                    return
            except Exception:
                pass
        await asyncio.sleep(0.5)
    raise RuntimeError("worker spawn timed out")


def log_tail(handle: WorkerHandle, max_bytes: int = 2000) -> str:
    try:
        data = Path(handle.log_path).read_bytes()[-max_bytes:]
        return data.decode("utf-8", "replace")
    except Exception:
        return ""


async def busy_with_turn(handle: WorkerHandle) -> bool:
    """Turno ativo em voo? (graceful drain — quem evicta decide o resto)

    Consulta as sessões recentes do worker e a sonda `/turn/active`. Sem
    sinal (worker lento, endpoint falhando) a resposta é SIM — lado seguro:
    um worker com turno rodando nunca é morto por uma consulta falha.
    """
    try:
        resp = await handle.client.get("/sessions", params={"limit": 10}, timeout=5.0)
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
